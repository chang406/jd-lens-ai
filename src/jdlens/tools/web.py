"""fetch_page (F3)와 공용 HTML 가져오기. LLM을 부르지 않는다."""
from __future__ import annotations

import re
from datetime import date, datetime, timezone
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup

from jdlens.models import PageContent, ToolError

USER_AGENT = "JDLens/0.1"
MAX_PAGE_CHARS = 6000
_NOISE_TAGS = ["script", "style", "nav", "header", "footer", "aside", "form", "noscript"]
_DATE_META = ["article:published_time", "og:published_time", "date", "pubdate", "publish-date"]
_JSONLD_DATE = re.compile(r'"datePublished"\s*:\s*"([^"]+)"')


class FetchError(Exception):
    """가져오기 실패. 도구 함수가 잡아서 ToolError로 바꾼다."""


def default_client() -> httpx.Client:
    return httpx.Client(timeout=10, follow_redirects=True, headers={"User-Agent": USER_AGENT})


def robots_allows(robots_txt: str, url: str) -> bool:
    parser = RobotFileParser()
    parser.parse(robots_txt.splitlines())
    return parser.can_fetch(USER_AGENT, url)


def fetch_html(url: str, client: httpx.Client) -> str:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise FetchError("http 또는 https 주소만 가져올 수 있습니다")
    robots = client.get(f"{parts.scheme}://{parts.netloc}/robots.txt")
    if robots.status_code == 200 and not robots_allows(robots.text, url):
        raise FetchError("robots.txt가 이 주소의 수집을 막고 있습니다")
    response = client.get(url)
    if response.status_code != 200:
        raise FetchError(f"페이지를 가져오지 못했습니다 (HTTP {response.status_code})")
    return response.text


def extract_main_text(html: str) -> str:
    """광고·메뉴 등 본문 외 영역을 빼고 줄 단위 텍스트로 만든다."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(_NOISE_TAGS):
        tag.decompose()
    root = soup.find("article") or soup.find("main") or soup.body or soup
    lines = (line.strip() for line in root.get_text("\n").splitlines())
    return "\n".join(line for line in lines if line)


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None


def extract_published_at(html: str) -> date | None:
    """메타 태그 → JSON-LD → <time> 순서로 게시일을 찾는다 (DECISION D21)."""
    soup = BeautifulSoup(html, "html.parser")
    for key in _DATE_META:
        tag = soup.find("meta", attrs={"property": key}) or soup.find("meta", attrs={"name": key})
        found = _parse_date(tag.get("content") if tag else None)
        if found:
            return found
    match = _JSONLD_DATE.search(html)
    if match and _parse_date(match.group(1)):
        return _parse_date(match.group(1))
    time_tag = soup.find("time", attrs={"datetime": True})
    return _parse_date(time_tag["datetime"]) if time_tag else None


def fetch_page(
    url: str, client: httpx.Client | None = None, now: datetime | None = None
) -> PageContent | ToolError:
    try:
        html = fetch_html(url, client or default_client())
    except FetchError as exc:
        return ToolError(error=str(exc))
    except httpx.HTTPError as exc:
        return ToolError(error=f"연결에 실패했습니다: {type(exc).__name__}")
    text = extract_main_text(html)[:MAX_PAGE_CHARS]
    if not text:
        return ToolError(error="본문을 찾지 못했습니다")
    return PageContent(
        url=url,
        text=text,
        published_at=extract_published_at(html),
        fetched_at=now or datetime.now(timezone.utc),
    )
