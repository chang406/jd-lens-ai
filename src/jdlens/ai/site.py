"""회사 알아보기(A51)의 규칙: 공식 사이트 후보 거르기, 사이트 링크 나누기, 블로그 글 후보.

네트워크와 LLM을 쓰지 않는다. 검색·열기·요약의 순서는 ai/company.py가 맡는다.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any
from urllib.parse import unquote, urlsplit

from jdlens.ai.news import NEWS_SITES, is_about, parse_page_age
from jdlens.verify import months_before

POST_MAX_AGE_MONTHS = 24  # 기술 글은 소식보다 오래 쓸모가 있다
MAX_POST_CANDIDATES = 60
MIN_TITLE_CHARS = 8

# 회사가 직접 운영하는 사이트가 아닌 곳: 채용·기업 정보·백과·SNS. 하위 도메인도 포함한다.
NOT_OFFICIAL: tuple[str, ...] = (
    "wanted.co.kr", "jobkorea.co.kr", "saramin.co.kr", "jumpit.co.kr", "jumpit.saramin.co.kr", "incruit.com",
    "rocketpunch.com", "theteams.kr", "demoday.co.kr", "jasoseol.com", "inthiswork.com", "catch.co.kr",
    "jobplanet.co.kr", "blind.com", "teamblind.com", "remember.co.kr", "programmers.co.kr", "zighang.com",
    "thevc.kr", "innoforest.co.kr", "oimarket.kr", "koraia.org", "cbinsights.com", "crunchbase.com", "nicebizinfo.com", "bizno.net",
    "wikipedia.org", "namu.wiki", "linkedin.com", "facebook.com", "instagram.com", "x.com", "twitter.com",
    "threads.com", "youtube.com", "google.com", "naver.com", "daum.net", "apple.com",
    *NEWS_SITES,
)
# 여러 회사가 블로그를 여는 곳. 공식 사이트로는 보지 않고 블로그로만 본다.
BLOG_HOSTS: tuple[str, ...] = (
    "medium.com", "velog.io", "tistory.com", "inblog.io", "inblog.ai", "github.io", "hashnode.dev", "brunch.co.kr",
)

_URL_RE = re.compile(r"https?://[^\s<>()\[\]\"'“”‘’]{4,300}")
_TAIL_RE = re.compile(r"(?:코리아|\s*korea)$", re.IGNORECASE)


def host_of(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def on_hosts(url: str, domains: Iterable[str]) -> bool:
    host = host_of(url)
    return any(host == d or host.endswith("." + d) for d in domains)


_BLOG_HOST_RE = re.compile(r"^(?:tech-?|dev-?)?blog\.|^tech\.", re.I)


def is_blog(url: str) -> bool:
    """주소만 봐도 블로그인가 (blog.회사.com, 회사.tistory.com)."""
    return on_hosts(url, BLOG_HOSTS) or bool(_BLOG_HOST_RE.match(host_of(url)))


def site_key(url: str) -> str:
    """같은 회사 사이트인지 비교할 이름: blog.a.co.kr → a.co.kr, www.a.com → a.com."""
    parts = host_of(url).split(".")
    n = 3 if len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in ("co", "or", "go", "ac", "re", "ne", "com") else 2
    return ".".join(parts[-n:])


def site_root(url: str) -> str:
    p = urlsplit(url)
    return f"{p.scheme}://{p.netloc}/"


_BLOG_SEG = re.compile(r"(?:tech-?|dev-?|engineering-?)?blog|engineering", re.I)
_SHARED_BLOGS = ("medium.com", "velog.io", "brunch.co.kr")  # 주소 첫 칸이 블로그 이름인 곳 (medium.com/회사/글)


def blog_home(url: str) -> str:
    """글 주소를 블로그 첫 화면 주소로: medium.com/회사/글 → medium.com/회사, 회사.com/blog/글 → 회사.com/blog."""
    p = urlsplit(url)
    parts = [s for s in p.path.split("/") if s]
    at = next((i for i, s in enumerate(parts) if _BLOG_SEG.fullmatch(s)), None)
    if at is not None and not {s.lower() for s in parts[at + 1:]} <= _LANG_SEG:
        return f"{p.scheme}://{p.netloc}/" + "/".join(parts[:at + 1])
    first = p.path.strip("/").split("/")[0]
    return f"{p.scheme}://{p.netloc}/{first}" if host_of(url) in _SHARED_BLOGS and first else url


_CAREER_HOST = re.compile(r"^(?:careers?|jobs?|recruit(?:ing)?|join)\.", re.I)


def is_careers_host(url: str) -> bool:
    return bool(_CAREER_HOST.match(host_of(url)))


def is_careers(url: str) -> bool:
    """채용 페이지 주소인가 (careers.회사.com, 회사.com/careers)."""
    return bool(is_careers_host(url) or _CAREER_SEG & set(_segments(url)[:2]))


def home_candidates(url: str) -> list[str]:
    """검색에서 고른 주소로 열어 볼 첫 화면들: 회사 대표 주소 → 그 주소의 첫 화면 → 고른 주소."""
    return list(dict.fromkeys([f"https://{site_key(url)}/", site_root(url), url]))


def mentions(company: str, title: str, text: str) -> bool:
    """이 회사의 페이지인가 (news.is_about). "가나코리아"는 사이트에서 "가나"로만 쓰기도 해 함께 본다."""
    names = [company]
    short = _TAIL_RE.sub("", company.strip())
    if short != company.strip() and len(short) >= 2:
        names.append(short)
    return any(is_about(n, title, text) for n in names)


def normalize_site(raw: str | None) -> str | None:
    """사용자가 적은 홈페이지 주소. "example.com"처럼 앞을 빼고 적어도 받는다. 주소가 아니면 ValueError."""
    s = (raw or "").strip()
    if not s:
        return None
    if not re.match(r"^[a-z][a-z0-9+.\-]{0,20}://", s, re.IGNORECASE):
        s = "https://" + s
    try:
        p = urlsplit(s)
        host = p.hostname or ""
        p.port  # noqa: B018 — 잘못된 포트면 ValueError
    except ValueError:
        raise ValueError("주소 형식이 아님") from None
    if p.scheme.lower() not in ("http", "https") or "." not in host or re.search(r"\s", s) or p.username or len(s) > 300:
        raise ValueError("주소 형식이 아님")
    return s


def posting_sites(texts: Iterable[str]) -> list[str]:
    """공고 본문에 적힌 회사 주소 후보(최대 2개). 채용·SNS·블로그 서비스 주소는 뺀다."""
    out: list[str] = []
    for t in texts:
        for m in _URL_RE.finditer(t):
            u = m.group(0).rstrip(".,;:!?")
            if host_of(u) and not on_hosts(u, NOT_OFFICIAL) and not on_hosts(u, BLOG_HOSTS):
                root = site_root(u)
                if root not in out:
                    out.append(root)
    return out[:2]


def official_results(results: Iterable[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    """검색 결과에서 채용·기업 정보·언론·SNS를 뺀 것."""
    out: dict[str, Mapping[str, Any]] = {}
    for r in results:
        u = str(r.get("url") or "")
        if host_of(u) and not on_hosts(u, NOT_OFFICIAL):
            out.setdefault(u, r)
    return out


# ---------------------------------------------------------------- 사이트 안의 링크

_ABOUT_SEG = {"company", "about", "about-us", "aboutus", "team", "culture", "people", "our-story", "story"}
_TECH_SEG = {"tech", "technology", "technologies"}
_CAREER_SEG = {"career", "careers", "jobs", "recruit", "recruiting", "join", "join-us"}
_SKIP_SEG = {"tag", "tags", "category", "categories", "author", "page", "search", "privacy", "terms", "login", "contact",
             "archive", "archives", "subscribe", "series", "policies"}
_LANG_SEG = {"ko", "kr", "en", "ja", "jp", "zh", "ar"}
_ABOUT_LABEL = re.compile(r"회사\s?소개|about\b|우리\s?(?:팀|회사)|팀\s?소개|일하는\s?(?:방식|문화)|조직\s?문화|인재상|culture", re.I)
_TECH_LABEL = re.compile(r"기술\s?소개|^(?:기술|technology)$", re.I)
_CAREER_LABEL = re.compile(r"채용|careers?\b|we'?re hiring", re.I)
_BLOG_LABEL = re.compile(r"블로그|\bblog\b", re.I)
_BLOG_URL = re.compile(r"(?:^|[./\-])(?:tech-?)?blog(?:[./\-]|$)|(?:^|[./\-])(?:engineering|devblog)(?:[./\-]|$)", re.I)
_TECHY = re.compile(r"tech|engineering|\bdev|기술|테크|개발", re.I)


@dataclass
class SiteLinks:
    about: list[str] = field(default_factory=list)
    tech: list[str] = field(default_factory=list)
    careers: list[str] = field(default_factory=list)
    blog: str | None = None
    blog_is_tech: bool = False  # 기술 블로그로 보이는가. 아니면 홍보·고객용 블로그일 수 있다


def _segments(url: str) -> list[str]:
    return [s.lower() for s in unquote(urlsplit(url).path).split("/") if s]


def sort_links(home: str, links: Iterable[Mapping[str, Any]]) -> SiteLinks:
    """홈 화면의 링크를 회사 소개·기술 소개·채용·블로그로 나눈다. 주소와 링크 글자만 본다."""
    out = SiteLinks()
    blogs: list[tuple[int, int, int, str]] = []
    key, root = site_key(home), _segments(home)
    for i, ln in enumerate(links):
        url, label = str(ln.get("url") or ""), str(ln.get("label") or "").strip()
        segs = _segments(url)
        if not host_of(url) or (segs == root and host_of(url) == host_of(home)) or _SKIP_SEG & set(segs):
            continue
        own = site_key(url) == key
        seg = set(segs[:2])
        blog_host = on_hosts(url, BLOG_HOSTS)
        if not segs and host_of(url).removeprefix("www.") in BLOG_HOSTS:
            continue  # 블로그 서비스의 첫 화면 ("Powered by …")
        if not on_hosts(url, NOT_OFFICIAL) and (
                blog_host or _BLOG_LABEL.search(label) or (own and _BLOG_URL.search(host_of(url) + urlsplit(url).path))):
            techy = 2 if _TECHY.search(f"{label} {url}") else 0
            blogs.append((-techy, len([s for s in segs if s not in _LANG_SEG]), i, url))
            continue
        if _CAREER_LABEL.search(label) or (own and _CAREER_SEG & seg):
            if not on_hosts(url, NOT_OFFICIAL):
                out.careers.append(url)
        elif own and len(segs) <= 3:
            if _ABOUT_LABEL.search(label) or _ABOUT_SEG & seg:
                out.about.append(url)
            elif _TECH_LABEL.search(label) or _TECH_SEG & seg:
                out.tech.append(url)
    if blogs:
        best = min(blogs)
        out.blog, out.blog_is_tech = blog_home(best[3]), best[0] < 0
    for name in ("about", "tech", "careers"):
        setattr(out, name, list(dict.fromkeys(getattr(out, name))))
    return out


def is_index(url: str) -> bool:
    """블로그의 첫 화면이나 태그·분류 목록인가 (글 하나가 아니다)."""
    segs = set(_segments(url))
    return not segs - _LANG_SEG or bool(_SKIP_SEG & segs)


# ---------------------------------------------------------------- 블로그 글


@dataclass(frozen=True)
class PostCandidate:
    url: str
    title: str
    published_at: date | None = None


def _as_date(value: Any) -> date | None:
    return value if isinstance(value, date) else parse_page_age(value, date.min) if value else None


_LABEL_DATE = re.compile(
    r"\b(January|February|March|April|May|June|July|August|September|October|November|December) (\d{1,2}), (20\d{2})\b"
    r"|\b(20\d{2})[.\-/] ?(\d{1,2})[.\-/] ?(\d{1,2})\b")
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")


def label_date(label: str) -> date | None:
    """글 목록의 링크 글자에 적힌 게시일 ("December 15, 2026", "2026.12.15")."""
    m = _LABEL_DATE.search(label)
    if not m:
        return None
    try:
        return date(int(m[3]), _MONTHS.index(m[1]) + 1, int(m[2])) if m[1] else date(int(m[4]), int(m[5]), int(m[6]))
    except ValueError:
        return None


def recent_enough(d: date | None, today: date) -> bool:
    """날짜를 모르면 통과시킨다 (화면에 "날짜 표시 없음"으로 보인다)."""
    return d is None or months_before(today, POST_MAX_AGE_MONTHS) <= d <= today


def post_candidates(
    blog_url: str, entries: Sequence[Mapping[str, Any]], links: Sequence[Mapping[str, Any]], today: date,
) -> list[PostCandidate]:
    """요약할 글 후보. 새 글 목록(RSS)의 글을 새것부터 두고, 첫 화면에 걸린 다른 글을 잇는다.
    새 글 목록에는 최근 10개쯤만 있는 블로그가 많다. 첫 화면 링크는 날짜를 몰라 열어 본 뒤 거른다."""
    feed: dict[str, PostCandidate] = {}
    old: set[str] = set()
    for e in entries:
        url, title, d = str(e.get("url") or ""), str(e.get("title") or ""), _as_date(e.get("published_at"))
        if host_of(url) and title:
            if recent_enough(d, today):
                feed.setdefault(url, PostCandidate(url, title, d))
            else:
                old.add(url)
    ranked = sorted(feed.values(), key=lambda p: p.published_at or date.min, reverse=True)
    out = {p.url: p for p in ranked}
    base = _segments(blog_url)
    in_path = any(_BLOG_SEG.fullmatch(s) for s in base)  # 회사 사이트 안의 블로그(회사.com/blog): 제품 소개 같은 다른 페이지를 뺀다
    for ln in links:
        url, title = str(ln.get("url") or ""), str(ln.get("label") or "").strip()
        segs = _segments(url)
        hosted = on_hosts(url, BLOG_HOSTS) and host_of(url) not in (*BLOG_HOSTS, *("www." + h for h in BLOG_HOSTS))
        # blog.회사.com으로 열어도 글 링크는 회사.inblog.io인 곳이 있다
        if not (host_of(url) == host_of(blog_url) or hosted) or len(title) < MIN_TITLE_CHARS or _SKIP_SEG & set(segs):
            continue
        if segs == base or set(segs) <= _LANG_SEG or (in_path and not any(_BLOG_SEG.fullmatch(s) for s in segs[:-1])):
            continue
        if host_of(url) in _SHARED_BLOGS:  # 같은 블로그의 글만 (글쓴이·다른 블로그 주소는 뺀다)
            if len(segs) <= len(base) or segs[:len(base)] != base:
                continue
            url = url.split("?", 1)[0]
        when = label_date(title)
        if url not in old and recent_enough(when, today):
            out.setdefault(url, PostCandidate(url, title[:200], when))
    return list(out.values())[:MAX_POST_CANDIDATES]
