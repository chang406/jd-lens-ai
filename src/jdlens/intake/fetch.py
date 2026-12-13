"""F1 URL 수집: 사용자가 준 URL 1건을 안전하게 가져온다 (PRD §8).

- http/https만. 호스트를 해석해 사설·루프백·링크로컬·멀티캐스트·예약·미지정 주소는 거부.
- 리다이렉트는 직접 따라가며(최대 5회) 매 홉마다 같은 검사를 한다.
- DNS 리바인딩 방어: 연결은 `PinnedTransport`가 그 자리에서 해석·검사한 IP로만 연다
  (URL 호스트를 IP로 바꾸고 Host 헤더·TLS SNI는 원래 호스트 이름). robots.txt·리다이렉트 모든 홉에 적용.
- 제한: 10초, 본문 2MB(스트리밍 중 중단), text/html·text/plain만.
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
from typing import Any
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup, Tag
from pydantic import BaseModel

USER_AGENT = "JDLensBot"
MAX_BYTES = 2 * 1024 * 1024
TIMEOUT_S = 10.0
MAX_REDIRECTS = 5
ALLOWED_TYPES = ("text/html", "text/plain")

Resolver = Callable[[str], list[str]]


class FetchResult(BaseModel):
    url: str
    final_url: str | None = None
    fetched_at: datetime
    title: str | None = None
    text: str = ""
    published_at: date | None = None
    error: str | None = None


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


def _get_limited(client: httpx.Client, url: str, resolver: Resolver) -> tuple[httpx.Response, bytes, str]:
    """리다이렉트를 직접 따라가며 본문을 받는다. (응답, 본문, 최종 URL)"""
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        check_url(current, resolver)
        with client.stream(
            "GET", current, headers={"User-Agent": USER_AGENT, "Accept": "text/html,text/plain"},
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
            if ctype not in ALLOWED_TYPES:
                raise _Blocked(f"허용되지 않는 콘텐츠 유형: {ctype or '(없음)'}")
            declared = resp.headers.get("content-length")
            if declared and declared.isdigit() and int(declared) > MAX_BYTES:
                raise _Blocked("본문이 2MB를 넘음")
            buf = bytearray()
            for chunk in resp.iter_bytes():
                buf.extend(chunk)
                if len(buf) > MAX_BYTES:
                    raise _Blocked("본문이 2MB를 넘음")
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
    rp = RobotFileParser()
    rp.parse(body.decode("utf-8", errors="replace").splitlines())
    return rp.can_fetch(USER_AGENT, url)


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
            return "\n".join(parts), (pos.strip() if isinstance(pos, str) and pos.strip() else None)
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
                    return body, (title.strip() if isinstance(title, str) else None)
    return None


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
    return text, title, published


def _decode(resp: httpx.Response, body: bytes) -> str:
    enc = resp.charset_encoding or "utf-8"
    try:
        return body.decode(enc)
    except (UnicodeDecodeError, LookupError):
        return body.decode("utf-8", errors="replace")


def fetch_url(
    url: str, *, resolver: Resolver | None = None, transport: httpx.BaseTransport | None = None
) -> FetchResult:
    """transport: PinnedTransport 안쪽에 둘 전송 계층 (테스트용 MockTransport 등). 모든 홉이 IP 고정을 거친다."""
    now = datetime.now(timezone.utc)
    res = resolver or default_resolver
    # transport를 직접 주면 httpx는 환경 변수 프록시를 쓰지 않는다 (프록시가 다시 해석하면 고정이 무의미).
    cl = httpx.Client(transport=PinnedTransport(res, inner=transport), timeout=TIMEOUT_S, trust_env=False)
    try:
        check_url(url, res)
        if not _robots_allows(cl, url, res):
            return FetchResult(url=url, fetched_at=now, error="robots.txt가 수집을 허용하지 않음")
        resp, body, final = _get_limited(cl, url, res)
        text_raw = _decode(resp, body)
        ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
        if ctype == "text/html":
            text, title, pub = html_to_text(text_raw)
        else:
            text, title, pub = text_raw.strip(), None, None
        return FetchResult(url=url, final_url=final, fetched_at=now, title=title, text=text, published_at=pub)
    except _Blocked as e:
        return FetchResult(url=url, fetched_at=now, error=str(e))
    except Exception as e:  # 네트워크 오류 등: 예외 대신 사유
        return FetchResult(url=url, fetched_at=now, error=f"수집 실패: {type(e).__name__}")
    finally:
        cl.close()
