"""F1 URL 수집: 사용자가 준 URL 1건을 안전하게 가져온다 (PRD §8).

- http/https만. 호스트를 해석해 사설·루프백·링크로컬·멀티캐스트·예약·미지정 주소는 거부.
- 리다이렉트는 직접 따라가며(최대 5회) 매 홉마다 같은 검사를 한다.
- DNS 리바인딩 방어: 연결은 `PinnedTransport`가 그 자리에서 해석·검사한 IP로만 연다
  (URL 호스트를 IP로 바꾸고 Host 헤더·TLS SNI는 원래 호스트 이름). robots.txt·리다이렉트 모든 홉에 적용.
- 제한: 10초, 본문 2MB(스트리밍 중 중단), text/html·text/plain만.
  사용자가 준 링크(`allow_pdf=True`)는 PDF도 10MB까지 읽는다 (A41).
  회사 정보·동향 페이지(`browse=True`)는 HTML을 5MB까지 받고, 링크와 새 글 목록(RSS·Atom)도 읽는다 (A51).
- robots.txt (JDLensBot): 가져오기 실패(네트워크/404)면 허용.
- 예외를 던지지 않고 FetchResult.error에 사유를 담는다.
"""
from __future__ import annotations

import ipaddress
import json
import re
import socket
from collections.abc import Callable
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import unquote, urljoin, urlsplit
from xml.etree import ElementTree

import httpx
from bs4 import BeautifulSoup, Tag
from pydantic import BaseModel

from jdlens.intake.files import FileReadError, read_pdf

USER_AGENT = "JDLensBot"
MAX_BYTES = 2 * 1024 * 1024
TIMEOUT_S = 10.0
MAX_REDIRECTS = 5
ALLOWED_TYPES = ("text/html", "text/plain")
PDF_TYPE = "application/pdf"
MAX_PDF_BYTES = 10 * 1024 * 1024
MAX_PDF_CHARS = 50_000
MAX_BROWSE_BYTES = 5 * 1024 * 1024  # 메뉴가 큰 기술 블로그는 글 한 편이 3MB를 넘기도 한다 (A51)
MAX_BROWSE_HTML_CHARS = 1_500_000  # 그중 해석하는 글자 (본문 시작부터)
FEED_TYPES = frozenset({"application/rss+xml", "application/atom+xml", "application/xml", "text/xml"})
MAX_LINKS = 200
MAX_ENTRIES = 50

Resolver = Callable[[str], list[str]]


class PageLink(BaseModel):
    url: str
    label: str = ""


class FeedEntry(BaseModel):
    url: str
    title: str
    published_at: date | None = None


class FetchResult(BaseModel):
    url: str
    final_url: str | None = None
    fetched_at: datetime
    title: str | None = None
    text: str = ""
    published_at: date | None = None
    error: str | None = None
    links: list[PageLink] = []  # browse=True일 때만: 페이지의 http(s) 링크 (메뉴·푸터 포함)
    description: str = ""  # browse=True일 때만: 페이지가 스스로 적은 소개 문구. 본문 맨 앞에도 넣는다
    feed_url: str | None = None  # browse=True일 때만: 페이지가 알려 주는 새 글 목록 주소
    entries: list[FeedEntry] = []  # 새 글 목록(RSS·Atom)을 열었을 때의 글들


class _Blocked(Exception):
    pass


def default_resolver(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    return list({i[4][0] for i in infos})


def _ip_blocked(addr: str) -> bool:
    try:
        ip = ipaddress.ip_address(addr.split("%")[0])
    except ValueError:
        return True
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return (
        ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
        or ip.is_reserved or ip.is_unspecified or not ip.is_global
    )


def _validated_ip(host: str, resolver: Resolver) -> str:
    """host를 해석해 모든 주소가 공개 주소일 때 연결에 쓸 IP 하나를 돌려준다. 아니면 _Blocked."""
    try:
        addrs = [host] if _is_ip_literal(host) else resolver(host)
    except OSError as e:
        raise _Blocked(f"호스트 해석 실패: {e}") from e
    if not addrs:
        raise _Blocked("호스트 해석 결과 없음")
    for a in addrs:
        if _ip_blocked(a):
            raise _Blocked(f"차단된 주소: {a}")
    clean = sorted(a.split("%")[0] for a in addrs)
    v4 = [a for a in clean if ":" not in a]
    return (v4 or clean)[0]


class PinnedTransport(httpx.BaseTransport):
    """요청마다 호스트를 해석·검사하고, 그 검사한 IP로만 연결한다 (검사와 연결 사이 재해석 없음).

    URL의 호스트를 검사한 IP로 바꾸고, Host 헤더와 TLS SNI(`sni_hostname`)는 원래 호스트 이름으로 둔다
    — 인증서 검증도 원래 이름으로 한다. 연결 재사용은 끈다(같은 IP의 다른 이름이 연결을 나눠 쓰지 않게).
    `inner`는 테스트용 (기본은 실제 네트워크 HTTPTransport).
    """

    def __init__(self, resolver: Resolver, inner: httpx.BaseTransport | None = None) -> None:
        self._resolver = resolver
        self._inner = inner or httpx.HTTPTransport(limits=httpx.Limits(max_keepalive_connections=0))

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.scheme not in ("http", "https"):
            raise _Blocked(f"허용되지 않는 스킴: {request.url.scheme}")
        host = request.url.host
        if not host:
            raise _Blocked("호스트가 없는 URL")
        ip = _validated_ip(host, self._resolver)
        if "host" not in request.headers:
            request.headers["Host"] = request.url.netloc.decode("ascii")
        request.url = request.url.copy_with(host=ip)
        if request.url.scheme == "https" and not _is_ip_literal(host):
            request.extensions = {**request.extensions, "sni_hostname": host}
        return self._inner.handle_request(request)

    def close(self) -> None:
        self._inner.close()


def check_url(url: str, resolver: Resolver) -> None:
    """안전하지 않으면 _Blocked."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise _Blocked(f"허용되지 않는 스킴: {parts.scheme or '(없음)'}")
    host = parts.hostname
    if not host:
        raise _Blocked("호스트가 없는 URL")
    _validated_ip(host, resolver)


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def _get_limited(
    client: httpx.Client, url: str, resolver: Resolver, types: frozenset[str] | set[str] | None = None,
    accept: str = "text/html,text/plain", max_bytes: int = MAX_BYTES,
) -> tuple[httpx.Response, bytes, str]:
    """리다이렉트를 직접 따라가며 본문을 받는다. (응답, 본문, 최종 URL)"""
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        check_url(current, resolver)
        with client.stream(
            "GET", current, headers={"User-Agent": USER_AGENT, "Accept": accept},
            follow_redirects=False, timeout=TIMEOUT_S,
        ) as resp:
            if resp.status_code in (301, 302, 303, 307, 308):
                loc = resp.headers.get("location")
                if not loc:
                    raise _Blocked("Location 없는 리다이렉트")
                current = urljoin(current, loc)
                continue
            if resp.status_code >= 400:
                raise _Blocked(f"HTTP {resp.status_code}")
            ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
            if ctype not in (types or ALLOWED_TYPES):
                raise _Blocked(f"허용되지 않는 콘텐츠 유형: {ctype or '(없음)'}")
            cap = MAX_PDF_BYTES if ctype == PDF_TYPE else max_bytes
            declared = resp.headers.get("content-length")
            if declared and declared.isdigit() and int(declared) > cap:
                raise _Blocked(f"본문이 {cap // (1024 * 1024)}MB를 넘음")
            buf = bytearray()
            for chunk in resp.iter_bytes():
                buf.extend(chunk)
                if len(buf) > cap:
                    raise _Blocked(f"본문이 {cap // (1024 * 1024)}MB를 넘음")
            return resp, bytes(buf), current
    raise _Blocked("리다이렉트가 너무 많음")


def _robots_allows(client: httpx.Client, url: str, resolver: Resolver) -> bool:
    parts = urlsplit(url)
    robots_url = f"{parts.scheme}://{parts.netloc}/robots.txt"
    try:
        check_url(robots_url, resolver)
        resp, body, _ = _get_limited_any(client, robots_url, resolver)
    except Exception:
        return True
    if resp.status_code >= 400:
        return True
    return robots_can_fetch(body.decode("utf-8", errors="replace"), USER_AGENT, url)


_MAX_ROBOTS_RULES = 2000
_MAX_ROBOTS_PATTERN = 500


def _robots_groups(text: str) -> list[tuple[list[str], list[tuple[bool, str]]]]:
    """[(user-agent 목록, [(allow?, 경로 패턴)])]. 연속한 User-agent 줄은 한 묶음이다."""
    groups: list[tuple[list[str], list[tuple[bool, str]]]] = []
    agents: list[str] = []
    rules: list[tuple[bool, str]] = []
    n = 0
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, _, val = line.partition(":")
        key, val = key.strip().lower(), val.strip()
        if key == "user-agent":
            if rules:
                groups.append((agents, rules))
                agents, rules = [], []
            agents.append(val.lower())
        elif key in ("allow", "disallow") and agents:
            n += 1
            if n > _MAX_ROBOTS_RULES:
                break
            if val or key == "allow":
                rules.append((key == "allow", val[:_MAX_ROBOTS_PATTERN]))
    if agents:
        groups.append((agents, rules))
    return groups


def _robots_match_len(pattern: str, path: str) -> int:
    """패턴이 경로 앞부분에 맞으면 패턴 길이, 아니면 -1. '*'는 아무 글자, 끝의 '$'는 경로 끝."""
    if not pattern:
        return -1
    anchored = pattern.endswith("$")
    segs = (pattern[:-1] if anchored else pattern).split("*")
    # 정규식 없이 맞춘다 (별표가 많은 패턴의 역추적 DoS 방지): 첫 조각은 앞부분, 나머지는 왼쪽부터 찾는다
    if not path.startswith(segs[0]):
        return -1
    pos = len(segs[0])
    middle, last = segs[1:-1], segs[-1] if len(segs) > 1 else None
    for seg in middle:
        i = path.find(seg, pos)
        if i < 0:
            return -1
        pos = i + len(seg)
    if last is None:
        return len(pattern) if not anchored or pos == len(path) else -1
    if anchored:
        return len(pattern) if path.endswith(last) and len(path) - len(last) >= pos else -1
    return len(pattern) if path.find(last, pos) >= 0 else -1


def robots_can_fetch(text: str, agent: str, url: str) -> bool:
    """RFC 9309 판정: 내 이름이 든 묶음(없으면 '*')에서 가장 길게 맞는 규칙을 따르고, 같으면 Allow.
    (표준 라이브러리 RobotFileParser는 먼저 적힌 규칙을 따라 "Allow: /"가 앞에 있으면 모두 허용한다.)"""
    parts = urlsplit(url)
    path = unquote(parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    groups = _robots_groups(text)
    me = agent.lower()
    mine = [r for ags, r in groups if any(a != "*" and a and a in me for a in ags)]
    rules = [x for r in mine for x in r] if mine else [x for ags, r in groups if "*" in ags for x in r]
    best_len, allowed = -1, True
    for allow, pat in rules:
        n = _robots_match_len(pat, path)
        if n > best_len or (n == best_len and allow and n >= 0):
            best_len, allowed = n, allow
    return allowed


def _get_limited_any(client: httpx.Client, url: str, resolver: Resolver):
    # robots.txt는 text/plain이지만 서버가 다른 유형을 줄 수 있어 유형 검사를 건너뛴다. 본문 제한은 같다.
    check_url(url, resolver)
    with client.stream("GET", url, headers={"User-Agent": USER_AGENT}, follow_redirects=False,
                       timeout=TIMEOUT_S) as resp:
        if resp.status_code in (301, 302, 303, 307, 308):
            loc = resp.headers.get("location")
            if not loc:
                raise _Blocked("redirect")
            nxt = urljoin(url, loc)
            check_url(nxt, resolver)
            if urlsplit(nxt).netloc != urlsplit(url).netloc:
                raise _Blocked("cross-host robots redirect")
            return _get_limited_any(client, nxt, resolver)
        buf = bytearray()
        for chunk in resp.iter_bytes():
            buf.extend(chunk)
            if len(buf) > MAX_BYTES:
                raise _Blocked("robots too large")
        return resp, bytes(buf), url


# ---------------- HTML → 텍스트 ----------------

_DROP = ("script", "style", "nav", "header", "footer", "aside", "form", "noscript", "template", "svg")
_BLOCK = {
    "p", "div", "section", "article", "main", "ul", "ol", "li", "br", "h1", "h2", "h3", "h4", "h5", "h6",
    "tr", "table", "dl", "dt", "dd", "blockquote", "pre", "hr",
}
_DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


def _parse_date(s: str | None) -> date | None:
    if not s:
        return None
    m = _DATE_RE.search(s)
    if not m:
        return None
    try:
        return date(int(m[1]), int(m[2]), int(m[3]))
    except ValueError:
        return None


_URL_DATE_RE = re.compile(r"/(20\d{2})(?:/(\d{2})/(\d{2})(?=/)|(\d{2})(\d{2})\d{6,14}(?=$|[/?]))")


def _url_date(url: str) -> date | None:
    """주소에 든 게시일: /2026/08/18/… 또는 /20260429095036…(날짜+시각이 이어진 기사 번호)."""
    m = _URL_DATE_RE.search(urlsplit(url).path[:500])
    if not m:
        return None
    try:
        return date(int(m[1]), int(m[2] or m[4]), int(m[3] or m[5]))
    except ValueError:
        return None


def _jsonld_date(soup: BeautifulSoup) -> date | None:
    def walk(o):
        if isinstance(o, dict):
            if "datePublished" in o and isinstance(o["datePublished"], str):
                yield o["datePublished"]
            for v in o.values():
                yield from walk(v)
        elif isinstance(o, list):
            for v in o:
                yield from walk(v)

    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or tag.get_text() or "")
        except ValueError:
            continue
        for v in walk(data):
            d = _parse_date(v)
            if d:
                return d
    return None


# 채용 사이트가 페이지 안에 넣어 두는 공고 데이터 (원티드 등 Next.js 페이지의 __NEXT_DATA__, A20).
# 화면 글자는 "상세 정보 더 보기"로 접힌 부분이 빠지고 버튼·저작권 문구가 섞이지만, 이 데이터에는 본문 전체가 있다.
_JD_FIELDS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("intro", "company_description", "companyIntro"), "회사 소개"),
    (("main_tasks", "mainTasks", "responsibilities"), "주요 업무"),
    (("requirements", "qualifications"), "자격 요건"),
    (("preferred_points", "preferredPoints", "preferred"), "우대 사항"),
    (("benefits",), "혜택 및 복지"),
)
_JD_MIN_FIELDS = 2  # 이 중 2개 이상 (주요 업무·자격 요건·우대 사항 등)이 글자로 있어야 공고 데이터로 본다


def _find_jd_dict(o: Any, depth: int = 0) -> dict | None:
    if depth > 12:
        return None
    if isinstance(o, dict):
        keys = {k for names, _ in _JD_FIELDS[1:] for k in names}
        hits = sum(1 for k in keys if isinstance(o.get(k), str) and o[k].strip())
        if hits >= _JD_MIN_FIELDS:
            return o
        for v in o.values():
            found = _find_jd_dict(v, depth + 1)
            if found is not None:
                return found
    elif isinstance(o, list):
        for v in o[:200]:
            found = _find_jd_dict(v, depth + 1)
            if found is not None:
                return found
    return None


def _text_of_field(v: str) -> str:
    if "<" in v and ">" in v:  # HTML 조각이면 글자만
        inner = BeautifulSoup(v, "html.parser")
        for br in inner.find_all("br"):
            br.replace_with("\n")
        for el in inner.find_all(["p", "li", "div"]):
            el.insert_after("\n")
        v = inner.get_text()
    return "\n".join(ln.strip() for ln in v.splitlines() if ln.strip())


def _find_company(o: Any, depth: int = 0) -> str | None:
    """페이지 데이터에서 회사 이름: company_name 또는 company.name."""
    if depth > 12:
        return None
    if isinstance(o, dict):
        for k in ("company_name", "companyName"):
            v = o.get(k)
            if isinstance(v, str) and 1 <= len(v.strip()) <= 40:
                return v.strip()
        c = o.get("company")
        if isinstance(c, dict):
            v = c.get("name") or c.get("company_name")
            if isinstance(v, str) and 1 <= len(v.strip()) <= 40:
                return v.strip()
        for v in o.values():
            found = _find_company(v, depth + 1)
            if found:
                return found
    elif isinstance(o, list):
        for v in o[:200]:
            found = _find_company(v, depth + 1)
            if found:
                return found
    return None


def _embedded_posting(soup: BeautifulSoup) -> tuple[str, str | None] | None:
    """페이지에 든 공고 데이터에서 (본문, 직무명). 없으면 None."""
    tag = soup.find("script", id="__NEXT_DATA__")
    if isinstance(tag, Tag):
        try:
            data = json.loads(tag.string or tag.get_text() or "")
        except ValueError:
            data = None
        jd = _find_jd_dict(data) if data is not None else None
        if jd is not None:
            parts: list[str] = []
            for names, heading in _JD_FIELDS:
                val = next((jd[k] for k in names if isinstance(jd.get(k), str) and jd[k].strip()), None)
                if val:
                    parts.append(f"[{heading}]\n{_text_of_field(val)}")
            pos = jd.get("position") or jd.get("title")
            pos = pos.strip() if isinstance(pos, str) and pos.strip() else None
            company = _find_company(data)
            if company and pos and company not in pos:
                pos = f"[{company}] {pos}"  # 동향 검색이 회사 이름을 찾을 수 있게
            return "\n".join(parts), pos
    # JSON-LD JobPosting 의 description (여러 채용 사이트가 넣는다)
    for t in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(t.string or t.get_text() or "")
        except ValueError:
            continue
        for o in data if isinstance(data, list) else [data]:
            if isinstance(o, dict) and o.get("@type") == "JobPosting" and isinstance(o.get("description"), str):
                body = _text_of_field(o["description"])
                if len(body) >= 200:
                    title = o.get("title")
                    title = title.strip() if isinstance(title, str) and title.strip() else None
                    org = o.get("hiringOrganization")
                    company = org.get("name") if isinstance(org, dict) else None
                    if title and isinstance(company, str) and company.strip() and company.strip() not in title:
                        title = f"[{company.strip()}] {title}"
                    return body, title
    return None


THIN_PAGE_CHARS = 400
_MAX_HARVEST_LINES = 400
_JSON_STR = re.compile(r'"((?:[^"\\]|\\.){12,4000})"')
_CSS_TOKEN = re.compile(r"^[a-z0-9:\-/\[\].%#!]+$")
_NOT_PROSE = re.compile(r"^(?:https?://|/|\.|#|[\w-]+\.(?:js|css|png|jpe?g|svg|webp|woff2?)$)|[{}<>]|\$\w|className|__")


def _prose(t: str) -> bool:
    """사람이 읽는 문장처럼 보이는 글인가 (클래스 이름·경로·코드 조각은 뺀다)."""
    t = t.strip()
    hangul = any("\uac00" <= ch <= "\ud7a3" for ch in t)
    if len(t) < (6 if hangul else 12) or len(t) > 4000 or " " not in t or _NOT_PROSE.search(t):
        return False
    toks = t.split()
    if all(_CSS_TOKEN.match(tok) for tok in toks) and any(("-" in tok or ":" in tok) for tok in toks):
        return False  # "flex items-center gap-2" 같은 클래스 목록
    letters = sum(ch.isalpha() for ch in t)
    return letters / len(t) >= 0.5


def _walk_strings(node: object, out: list[str]) -> None:
    if isinstance(node, str):
        out.append(node)
    elif isinstance(node, dict):
        for v in node.values():
            _walk_strings(v, out)
    elif isinstance(node, list):
        for v in node:
            _walk_strings(v, out)


def _thin_page_text(soup: BeautifulSoup) -> str:
    """스크립트로 그리는 페이지에서 글을 모은다: 소개 문구, 페이지 데이터(JSON) 속 문장, noscript, 이미지 설명, 링크."""
    found: list[str] = []
    for key in ("description", "og:description", "twitter:description"):
        tag = soup.find("meta", attrs={"name": key}) or soup.find("meta", attrs={"property": key})
        if isinstance(tag, Tag) and tag.get("content"):
            found.append(str(tag["content"]))
    for sc in soup.find_all("script"):
        body = sc.string or sc.get_text() or ""
        if not body.strip():
            continue
        typ = str(sc.get("type", "")).lower()
        strings: list[str] = []
        if "json" in typ or sc.get("id") == "__NEXT_DATA__":
            try:
                _walk_strings(json.loads(body), strings)
            except ValueError:
                pass
        else:
            # Next.js 앱 라우터(self.__next_f), Nuxt 등: 스크립트 안 문자열 조각을 꺼낸다.
            for m in _JSON_STR.finditer(body[:2_000_000]):
                try:
                    v = json.loads('"' + m.group(1) + '"')
                except ValueError:
                    continue
                if not isinstance(v, str):
                    continue
                for part in v.split("\n"):
                    part = re.sub(r"^[0-9a-zA-Z]{1,6}:", "", part.strip())  # RSC 줄 머리표 (예: "1a:")
                    if part[:1] in "[{":
                        try:
                            _walk_strings(json.loads(part), strings)
                            continue
                        except ValueError:
                            pass
                    strings.append(part)
        found.extend(strings)
    for ns in soup.find_all("noscript"):
        found.append(BeautifulSoup(ns.decode_contents(), "html.parser").get_text("\n"))
    for img in soup.find_all("img", alt=True):
        found.append(str(img["alt"]))
    lines: list[str] = []
    seen: set[str] = set()
    for chunk in found:
        for ln in str(chunk).split("\n"):
            ln = re.sub(r"\s+", " ", ln).strip()
            if _prose(ln) and ln not in seen:
                seen.add(ln)
                lines.append(ln)
    links: list[str] = []
    for a in soup.find_all("a", href=True):
        href = str(a["href"])
        label = a.get_text(" ", strip=True)
        if href.startswith("http") and label and len(label) <= 80 and f"{label}: {href}" not in seen:
            seen.add(f"{label}: {href}")
            links.append(f"링크 {label}: {href}")
    return "\n".join((lines + links[:30])[:_MAX_HARVEST_LINES])


def html_to_text(html: str) -> tuple[str, str | None, date | None]:
    """(본문 텍스트, 제목, 게시일). 페이지에 공고 데이터가 들어 있으면 화면 글자 대신 그것을 쓴다."""
    soup = BeautifulSoup(html, "html.parser")

    title = None
    og = soup.find("meta", attrs={"property": "og:title"})
    if isinstance(og, Tag) and og.get("content"):
        title = str(og["content"]).strip()
    if not title and soup.title and soup.title.get_text(strip=True):
        title = soup.title.get_text(strip=True)

    published: date | None = None
    for key in ("article:published_time", "og:published_time", "date", "pubdate"):
        tag = soup.find("meta", attrs={"property": key}) or soup.find("meta", attrs={"name": key})
        if isinstance(tag, Tag):
            published = _parse_date(str(tag.get("content", "")))
            if published:
                break
    if not published:
        published = _jsonld_date(soup)
    if not published:
        t = soup.find("time", attrs={"datetime": True})
        if isinstance(t, Tag):
            published = _parse_date(str(t["datetime"]))

    embedded = _embedded_posting(soup)
    if embedded is not None and embedded[0].strip():
        body, job_title = embedded
        return body, job_title or title, published

    for t in soup.find_all(_DROP):
        t.decompose()
    for t in soup.find_all(string=lambda s: s.__class__.__name__ == "Comment"):
        t.extract()
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for el in soup.find_all(list(_BLOCK - {"br"})):
        el.insert_before("\n")
        el.insert_after("\n")
    raw = (soup.body or soup).get_text()
    lines = [re.sub(r"[ \t ]+", " ", ln).strip() for ln in raw.split("\n")]
    text = "\n".join(ln for ln in lines if ln)
    if len(text) < THIN_PAGE_CHARS:
        # 화면을 스크립트로 그리는 페이지(인터랙티브 웹 포트폴리오 등): 페이지에 함께 내려온 데이터에서 글을 모은다.
        extra = _thin_page_text(BeautifulSoup(html, "html.parser"))
        if len(extra) > len(text):
            text = (text + "\n" + extra).strip() if text else extra
    return text, title, published


_META_CHARSET_RE = re.compile(rb"charset\s{0,3}=\s{0,3}[\"']?([A-Za-z0-9_\-]{2,20})", re.IGNORECASE)


def _decode(resp: httpx.Response, body: bytes) -> str:
    enc = resp.charset_encoding
    if not enc:  # 헤더에 없으면 HTML 앞부분의 meta charset (오래된 국내 사이트의 euc-kr)
        m = _META_CHARSET_RE.search(body[:2048])
        enc = m.group(1).decode("ascii") if m else "utf-8"
    if enc.lower() in ("euc-kr", "ks_c_5601-1987", "ksc5601"):
        enc = "cp949"  # 브라우저처럼 확장 완성형까지 읽는다
    try:
        return body.decode(enc)
    except (UnicodeDecodeError, LookupError):
        return body.decode("utf-8", errors="replace")


# ---------------------------------------------------------------- 스크립트 번들 (A26)

_SCRIPT_TYPES = frozenset({"application/javascript", "text/javascript", "application/x-javascript", "module"})
_MAX_BUNDLE_LINES = 600
_JS_STRINGS = (
    re.compile(r'"((?:[^"\\\n]|\\.){4,3000})"'),
    re.compile(r"'((?:[^'\\\n]|\\.){4,3000})'"),
    re.compile(r"`((?:[^`\\]|\\.){4,3000})`"),
)
_JS_ESC = re.compile(r"\\(u\{[0-9a-fA-F]{1,6}\}|u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|.)", re.S)
_LINK_HOSTS = re.compile(r"^https://(?:www\.)?(?:github\.com|gitlab\.com|velog\.io|[\w-]+\.tistory\.com|medium\.com|"
                         r"[\w-]+\.vercel\.app|[\w-]+\.netlify\.app|[\w-]+\.github\.io|youtu\.be|www\.youtube\.com)/\S{2,200}$")


def _unescape_js(t: str) -> str:
    def rep(m: re.Match[str]) -> str:
        e = m.group(1)
        if e.startswith("u{"):
            return chr(int(e[2:-1], 16))
        if e[0] == "u":
            return chr(int(e[1:], 16))
        if e[0] == "x":
            return chr(int(e[1:], 16))
        return {"n": "\n", "t": " ", "r": ""}.get(e, e)
    try:
        return _JS_ESC.sub(rep, t)
    except (ValueError, OverflowError):
        return t


def _entry_script(html: str, page_url: str) -> str | None:
    """같은 사이트의 진입 스크립트 하나 (module 우선)."""
    soup = BeautifulSoup(html, "html.parser")
    host = urlsplit(page_url).hostname
    cands: list[tuple[int, str]] = []
    for sc in soup.find_all("script", src=True):
        u = urljoin(page_url, str(sc["src"]))
        if urlsplit(u).scheme in ("http", "https") and urlsplit(u).hostname == host:
            cands.append((0 if str(sc.get("type", "")).lower() == "module" else 1, u))
    return sorted(cands, key=lambda c: c[0])[0][1] if cands else None


def bundle_strings(js: str) -> str:
    """JS 번들에서 사람이 읽는 한국어 문장과 프로젝트 링크를 꺼낸다. 코드는 실행하지 않는다."""
    lines: list[str] = []
    links: list[str] = []
    seen: set[str] = set()
    for rx in _JS_STRINGS:
        for m in rx.finditer(js):
            raw = m.group(1)
            if rx.pattern.startswith("`"):
                raw = re.sub(r"\$\{[^}]*\}", " ", raw)
            v = _unescape_js(raw)
            if _LINK_HOSTS.match(v.strip()):
                if v.strip() not in seen:
                    seen.add(v.strip())
                    links.append("링크 " + v.strip())
                continue
            for part in v.split("\n"):
                part = re.sub(r"\s+", " ", part).strip()
                if part and part not in seen and _prose_ko(part):
                    seen.add(part)
                    lines.append(part)
    return "\n".join(lines[:_MAX_BUNDLE_LINES] + links[:30])


def _prose_ko(t: str) -> bool:
    hangul = sum("\uac00" <= ch <= "\ud7a3" for ch in t)
    if hangul < 2 or len(t) > 3000:
        return False
    return len(t) >= 6 and _prose(t) or (hangul >= 4 and " " not in t and len(t) <= 30)


def _bundle_text(cl: httpx.Client, html: str, page_url: str, res: Resolver) -> str:
    """화면을 스크립트로 그리는 페이지: 같은 사이트 진입 번들 하나를 받아 글을 꺼낸다 (2MB·시간 제한 동일)."""
    src = _entry_script(html, page_url)
    if not src:
        return ""
    try:
        check_url(src, res)
        if not _robots_allows(cl, src, res):
            return ""
        resp, body, _ = _get_limited(cl, src, res, types=_SCRIPT_TYPES, accept="application/javascript,text/javascript")
    except Exception:  # 번들을 못 받으면 원래 글만 쓴다 (실패 표시는 호출한 쪽의 글자 수 기준이 맡는다)
        return ""
    return bundle_strings(_decode(resp, body))



# ---------------------------------------------------------------- 회사 정보용: 링크와 새 글 목록 (A51)

_CONTENT_START_RE = re.compile(r"<(?:article|main)[\s>]", re.IGNORECASE)
_HEAD_CHARS = 100_000
_FEED_PATH_RE = re.compile(r"/(?:rss|feed|atom|index)(?:\.xml)?/?$", re.IGNORECASE)


def _cut_big_html(html: str) -> str:
    """아주 큰 페이지는 머리(제목·날짜·피드 주소)와 본문 시작 뒤만 남긴다. 앞쪽 메뉴가 수 MB인 블로그가 있다."""
    if len(html) <= MAX_BROWSE_HTML_CHARS:
        return html
    head = html.find("</head>", 0, _HEAD_CHARS)
    head = head + len("</head>") if head >= 0 else 0  # 머리만: 닫히지 않은 메뉴 태그가 본문을 삼키지 않게
    m = _CONTENT_START_RE.search(html, head)
    start = m.start() if m else head
    return html[:head] + "\n" + html[start:start + MAX_BROWSE_HTML_CHARS]


def _http_url(base: str, href: str) -> str | None:
    try:
        u = urljoin(base, href.strip()).split("#", 1)[0]
        parts = urlsplit(u)
        return u if parts.scheme in ("http", "https") and parts.hostname and len(u) <= 1000 else None
    except ValueError:
        return None


def page_links(html: str, base: str) -> tuple[list[PageLink], str | None]:
    """(페이지의 http(s) 링크, 새 글 목록 주소). 같은 주소는 글자가 있는 첫 링크만 남긴다."""
    soup = BeautifulSoup(html, "html.parser")
    found: dict[str, str] = {}
    for a in soup.find_all("a", href=True):
        u = _http_url(base, str(a["href"]))
        if u is None:
            continue
        label = re.sub(r"\s+", " ", a.get_text(" ", strip=True) or str(a.get("aria-label") or ""))[:200]
        if u not in found and len(found) >= MAX_LINKS:
            break
        if not found.get(u):
            found[u] = label
    feed = None
    for ln in soup.find_all("link", href=True):
        if str(ln.get("type", "")).lower() in ("application/rss+xml", "application/atom+xml"):
            feed = _http_url(base, str(ln["href"]))
            if feed:
                break
    if feed is None:  # 머리에 적지 않고 "RSS" 링크만 둔 블로그
        feed = next((u for u, t in found.items()
                     if t.strip().lower() in ("rss", "rss feed", "feed", "피드")
                     and _FEED_PATH_RE.search(urlsplit(u).path)), None)
    return [PageLink(url=u, label=t) for u, t in found.items()], feed


def page_description(html: str) -> str:
    """페이지가 스스로 적은 소개 문구 (meta description). 회사 첫 화면은 이 한 줄이 가장 또렷한 소개인 곳이 많다."""
    soup = BeautifulSoup(html[:_HEAD_CHARS], "html.parser")
    for attrs in ({"name": "description"}, {"property": "og:description"}):
        tag = soup.find("meta", attrs=attrs)
        if isinstance(tag, Tag):
            text = re.sub(r"\s+", " ", str(tag.get("content") or "")).strip()
            if text:
                return text[:300]
    return ""


def _feed_date(value: str | None) -> date | None:
    if not value:
        return None
    d = _parse_date(value)
    if d:
        return d
    try:
        return parsedate_to_datetime(value.strip()).date()
    except (TypeError, ValueError, IndexError, OverflowError):
        return None


def parse_feed(xml: str, base: str) -> list[FeedEntry]:
    """RSS·Atom의 글 제목·주소·날짜. DTD·엔티티 선언이 있으면 읽지 않는다 (엔티티 확장 공격)."""
    if re.search(r"<!(?:DOCTYPE|ENTITY)", xml, re.IGNORECASE):
        raise _Blocked("DTD가 든 XML은 읽지 않음")
    try:
        root = ElementTree.fromstring(xml.lstrip("\ufeff \r\n\t").encode("utf-8"),
                                      parser=ElementTree.XMLParser(encoding="utf-8"))
    except (ElementTree.ParseError, ValueError) as e:
        raise _Blocked("XML을 읽을 수 없음") from e

    def name(el: ElementTree.Element) -> str:
        return el.tag.rsplit("}", 1)[-1].lower() if isinstance(el.tag, str) else ""

    out: list[FeedEntry] = []
    for item in root.iter():
        if name(item) not in ("item", "entry"):
            continue
        title, link, dates = "", None, {}
        for ch in item:
            n = name(ch)
            if n == "title":
                title = BeautifulSoup("".join(ch.itertext()), "html.parser").get_text(" ", strip=True)
            elif n == "link" and link is None:
                if ch.get("href"):
                    link = ch.get("href") if ch.get("rel", "alternate") == "alternate" else None
                else:
                    link = (ch.text or "").strip() or None
            elif n in ("pubdate", "published", "date", "updated"):
                dates[n] = _feed_date(ch.text)
        u = _http_url(base, link) if link else None
        if u and title:
            when = next((dates[k] for k in ("published", "pubdate", "date", "updated") if dates.get(k)), None)
            out.append(FeedEntry(url=u, title=re.sub(r"\s+", " ", title)[:200], published_at=when))
        if len(out) >= MAX_ENTRIES:
            break
    return out


def fetch_url(
    url: str, *, resolver: Resolver | None = None, transport: httpx.BaseTransport | None = None,
    allow_pdf: bool = False, browse: bool = False,
) -> FetchResult:
    """allow_pdf: 사용자가 준 링크가 PDF 파일이면 글자를 꺼낸다 (동향 페이지 읽기에는 쓰지 않는다).
    browse: 회사 정보·동향용. 큰 페이지(5MB)와 새 글 목록(RSS·Atom)도 받고, 페이지 안의 링크를 함께 돌려준다 (A51).
    transport: PinnedTransport 안쪽에 둘 전송 계층 (테스트용 MockTransport 등). 모든 홉이 IP 고정을 거친다."""
    now = datetime.now(timezone.utc)
    res = resolver or default_resolver
    # transport를 직접 주면 httpx는 환경 변수 프록시를 쓰지 않는다 (프록시가 다시 해석하면 고정이 무의미).
    cl = httpx.Client(transport=PinnedTransport(res, inner=transport), timeout=TIMEOUT_S, trust_env=False)
    try:
        check_url(url, res)
        if not _robots_allows(cl, url, res):
            return FetchResult(url=url, fetched_at=now, error="robots.txt가 수집을 허용하지 않음")
        if allow_pdf:
            resp, body, final = _get_limited(
                cl, url, res, types={*ALLOWED_TYPES, PDF_TYPE}, accept=f"text/html,text/plain,{PDF_TYPE}")
        elif browse:
            resp, body, final = _get_limited(
                cl, url, res, types={*ALLOWED_TYPES, *FEED_TYPES}, max_bytes=MAX_BROWSE_BYTES,
                accept="text/html,application/rss+xml,application/atom+xml,application/xml;q=0.9,text/plain;q=0.8")
        else:
            resp, body, final = _get_limited(cl, url, res)
        ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
        if ctype == PDF_TYPE:
            try:
                got = read_pdf(body, MAX_PDF_CHARS)
            except FileReadError as e:
                return FetchResult(url=url, fetched_at=now, error=f"PDF 읽기 실패: {e.status}")
            return FetchResult(url=url, final_url=final, fetched_at=now, title=got.title, text=got.text)
        text_raw = _decode(resp, body)
        if ctype in FEED_TYPES:
            entries = parse_feed(text_raw, final)
            return FetchResult(url=url, final_url=final, fetched_at=now, entries=entries,
                               text="\n".join(e.title for e in entries))
        links: list[PageLink] = []
        feed_url: str | None = None
        description = ""
        if ctype == "text/html":
            if browse:
                text_raw = _cut_big_html(text_raw)
                links, feed_url = page_links(text_raw, final)
                description = page_description(text_raw)
            text, title, pub = html_to_text(text_raw)
            pub = pub or _url_date(final)  # 페이지에 날짜 표시가 없을 때만
            if len(text) < THIN_PAGE_CHARS:
                extra = _bundle_text(cl, text_raw, final, res)
                if extra:
                    text = (text + "\n" + extra).strip()
        else:
            text, title, pub = text_raw.strip(), None, None
        if description and description not in text:
            text = f"{description}\n{text}"
        return FetchResult(url=url, final_url=final, fetched_at=now, title=title, text=text, published_at=pub,
                           links=links, feed_url=feed_url, description=description)
    except _Blocked as e:
        return FetchResult(url=url, fetched_at=now, error=str(e))
    except Exception as e:  # 네트워크 오류 등: 예외 대신 사유
        return FetchResult(url=url, fetched_at=now, error=f"수집 실패: {type(e).__name__}")
    finally:
        cl.close()
