from datetime import date

import httpx

from conftest import NOW
from jdlens.models import PageContent, ToolError
from jdlens.tools.web import MAX_PAGE_CHARS, extract_published_at, fetch_page


def _client(html: str, robots: str = "") -> httpx.Client:
    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text=robots)
        return httpx.Response(200, text=html)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_published_date_from_meta_jsonld_and_time_tag():
    assert extract_published_at('<meta property="article:published_time" content="2026-10-01T09:00:00+09:00">') == date(2026, 10, 1)
    assert extract_published_at('<script type="application/ld+json">{"datePublished": "2026-09-15"}</script>') == date(2026, 9, 15)
    assert extract_published_at('<time datetime="2026-08-02">8월 2일</time>') == date(2026, 8, 2)


def test_missing_or_broken_date_is_none():
    assert extract_published_at("<p>날짜 없음</p>") is None
    assert extract_published_at('<meta name="date" content="어제">') is None


def test_fetch_page_strips_menu_and_caps_length():
    html = f"<body><nav>메뉴</nav><article><p>{'가' * 7000}</p></article><footer>광고</footer></body>"
    page = fetch_page("https://news.example.com/a", _client(html), NOW)
    assert isinstance(page, PageContent)
    assert len(page.text) == MAX_PAGE_CHARS and "메뉴" not in page.text
    assert page.published_at is None and page.fetched_at == NOW


def test_fetch_page_blocked_by_robots_returns_error():
    result = fetch_page("https://news.example.com/a", _client("<p>x</p>", "User-agent: *\nDisallow: /"), NOW)
    assert isinstance(result, ToolError)
