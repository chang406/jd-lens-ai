import httpx
import pytest

from conftest import NOW, read_fixture
from jdlens.models import Posting, ToolError
from jdlens.tools.posting import build_posting, detect_heading, fetch_job_posting, split_sections

FIXTURES = ["posting_synthetic_a.txt", "posting_synthetic_b.txt", "posting_synthetic_c.txt"]


@pytest.mark.parametrize("name", FIXTURES)
def test_fixture_is_split_into_core_sections(name):
    sections = {s.section for s in split_sections(read_fixture(name))}
    assert {"duties", "required", "preferred", "etc"} <= sections


def test_sentences_land_in_the_right_section():
    by_id = {s.sent_id: s.text for s in split_sections(read_fixture("posting_synthetic_a.txt"))}
    assert by_id["intro-1"].startswith("한빛AI ML 플랫폼팀")
    assert by_id["required-1"] == "Python 개발 경험"
    assert by_id["preferred-2"] == "Terraform 사용 경험"
    assert "가장 중요하게" in by_id["duties-2"]


def test_bullet_line_is_not_a_heading():
    assert detect_heading("- 필수 교육 이수") is None
    assert detect_heading("■ 우대사항") == "preferred"
    assert detect_heading("Preferred Qualifications") == "preferred"


def test_empty_text_returns_error():
    assert isinstance(build_posting("  \n ", None, NOW), ToolError)


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _page_html() -> str:
    body = read_fixture("posting_synthetic_a.txt").replace("\n", "<br>\n")
    return f"<html><body><nav>메뉴</nav><main>{body}</main><script>x()</script></body></html>"


def test_fetch_keeps_url_and_time():
    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, text=_page_html())

    result = fetch_job_posting("https://jobs.example.com/1", _client(handler), NOW)
    assert isinstance(result, Posting)
    assert (result.url, result.fetched_at) == ("https://jobs.example.com/1", NOW)
    assert "메뉴" not in result.text
    assert any(s.sent_id == "required-1" for s in result.sentences)


def test_fetch_respects_robots_txt():
    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /")
        raise AssertionError("막힌 페이지를 요청하면 안 된다")

    result = fetch_job_posting("https://jobs.example.com/1", _client(handler), NOW)
    assert isinstance(result, ToolError) and "robots.txt" in result.error


def test_fetch_failure_returns_error_not_exception():
    def handler(request):
        raise httpx.ConnectError("down")

    assert isinstance(fetch_job_posting("https://jobs.example.com/1", _client(handler), NOW), ToolError)
    assert isinstance(fetch_job_posting("file:///etc/passwd", _client(handler), NOW), ToolError)


def test_short_dynamic_page_asks_for_paste():
    def handler(request):
        return httpx.Response(404) if request.url.path == "/robots.txt" else httpx.Response(200, text="<div id=root></div>")

    result = fetch_job_posting("https://jobs.example.com/1", _client(handler), NOW)
    assert isinstance(result, ToolError) and "붙여넣어" in result.error
