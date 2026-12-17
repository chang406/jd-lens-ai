"""글·링크·파일 어느 쪽으로 넣어도 같은 분석으로 이어지는지 (DECISION A41). 키·네트워크 없음."""
from __future__ import annotations

import io
import zipfile
from datetime import datetime, timezone

import httpx
import pytest
from fastapi.testclient import TestClient
from test_security import LINE, _pdf

from jdlens import pipeline
from jdlens.config import Settings
from jdlens.intake import files as F
from jdlens.intake.fetch import FetchResult, fetch_url
from jdlens.intake.source import links_only, material_link
from jdlens.web import app as web_app
from jdlens.web.app import create_app

POSTING = (
    "[새벽랩] 배치 플랫폼 엔지니어\n"
    "새벽랩은 물류 회사의 야간 배치를 대신 운영하는 팀입니다.\n"
    "주요 업무\n"
    "밤사이 멈춘 배치 작업의 원인을 찾아 재시도 규칙을 설계합니다\n"
    "폐쇄망 서버실에 설치할 오프라인 배포 패키지를 만듭니다\n"
    "자격 요건\n"
    "Python으로 서비스를 개발하고 운영해 본 경험\n"
    "Linux 서버 문제를 로그와 지표로 좁혀 본 경험\n"
    "우대 사항\n"
    "워크플로 도구를 직접 운영해 본 경험\n"
)
RESUME = "야간 배치 재시도 도구를 Python으로 만들어 장애 대응 시간을 줄였습니다."
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _docx(text: str, *, xml: bytes | None = None) -> bytes:
    body = "".join(f'<w:p><w:r><w:t xml:space="preserve">{ln}</w:t></w:r></w:p>' for ln in text.splitlines())
    xml = xml or f'<?xml version="1.0"?><w:document xmlns:w="{W}"><w:body>{body}</w:body></w:document>'.encode()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", xml)
    return buf.getvalue()


def _page(text: str, title: str | None = None, error: str | None = None):
    seen: list[str] = []

    def fetch(url: str) -> FetchResult:
        seen.append(url)
        return FetchResult(url=url, final_url=url, fetched_at=datetime.now(timezone.utc), title=title,
                           text=text, error=error)

    fetch.seen = seen  # type: ignore[attr-defined]
    return fetch


def _client(fetcher=None, **settings) -> TestClient:
    settings.setdefault("rate_limit_per_min", 1000)
    return TestClient(create_app(Settings(**settings), fetcher=fetcher or _page(POSTING)), raise_server_exceptions=False)


def _upload(c: TestClient, files, **data):
    return c.post("/api/analyze/upload", data=data, files=files)


def _texts(rep: dict) -> list[str]:
    return [s["text"] for s in rep["posting"]["sentences"]]


# ------------------------------------------------------------------ 글인지 링크인지


@pytest.mark.parametrize("text,want", [
    ("https://jobs.example.com/1", ["https://jobs.example.com/1"]),
    ("  https://jobs.example.com/1?a=b#c \n", ["https://jobs.example.com/1?a=b#c"]),
    ("jobs.example.com/wd/1", ["https://jobs.example.com/wd/1"]),
    ("www.example.co.kr", ["https://www.example.co.kr"]),
    ("[새벽랩] 배치 엔지니어 채용\nhttps://jobs.example.com/1", ["https://jobs.example.com/1"]),
    ("이 공고 봐줘 (https://jobs.example.com/1).", ["https://jobs.example.com/1"]),
    ("https://a.example/1\nhttps://b.example/2", ["https://a.example/1", "https://b.example/2"]),
    (POSTING + "\n자세히: https://jobs.example.com/1", []),
    ("Python/Go 개발자", []),
    ("CI/CD", []),
    ("", []),
])
def test_links_only(text, want):
    assert links_only(text) == want


def test_material_link_label_only_when_allowed():
    assert material_link("<https://me.example/p>") == "https://me.example/p"
    assert material_link("포트폴리오: https://me.example/p") is None
    assert material_link("포트폴리오: https://me.example/p", labeled=True) == "https://me.example/p"
    assert material_link("- GitHub : https://me.example/p", labeled=True) == "https://me.example/p"
    assert material_link("https://me.example/p 에서 배포 도구를 만들었습니다", labeled=True) is None


# ------------------------------------------------------------------ 공고: 세 가지 길


def test_posting_same_sentences_from_text_link_docx_and_txt():
    fetch = _page(POSTING, title="[새벽랩] 배치 플랫폼 엔지니어")
    c = _client(fetch)
    by_text = c.post("/api/analyze", json={"text": POSTING}).json()
    by_link = c.post("/api/analyze", json={"text": "공고 https://jobs.example.com/1"}).json()
    by_docx = _upload(c, [("posting_file", ("공고.docx", _docx(POSTING), "application/octet-stream"))]).json()
    by_txt = _upload(c, [("posting_file", ("공고.txt", POSTING.encode("utf-16"), "text/plain"))]).json()
    assert _texts(by_text) and any("재시도 규칙" in t for t in _texts(by_text))
    assert _texts(by_link) == _texts(by_docx) == _texts(by_txt) == _texts(by_text)
    assert fetch.seen == ["https://jobs.example.com/1"]
    assert by_link["posting"]["source_url"] == "https://jobs.example.com/1"
    assert by_link["posting"]["title"] == "[새벽랩] 배치 플랫폼 엔지니어"


def test_posting_file_and_materials_together():
    r = _upload(_client(), [("posting_file", ("공고.docx", _docx(POSTING), "")),
                            ("files", ("이력서.docx", _docx(RESUME), "")),
                            ("files", ("메모.txt", "Docker 환경 정리".encode(), "text/plain"))],
                materials="저는 백엔드 개발자입니다.")
    assert r.status_code == 200, r.text
    rep = r.json()
    assert [(s["kind"], s["status"]) for s in rep["material_sources"]] == [
        ("text", "read"), ("file", "read"), ("file", "read")]
    assert any("재시도 도구" in ln["text"] for ln in rep["materials"]["lines"])


def test_posting_accepts_exactly_one_source():
    c = _client()
    r = _upload(c, [("posting_file", ("공고.txt", POSTING.encode(), "text/plain"))], text=POSTING)
    assert r.status_code == 400 and r.json()["field"] == "posting"
    r = c.post("/api/analyze", json={"text": "https://a.example/1 https://b.example/2"})
    assert r.status_code == 400 and "하나만" in r.json()["error"]


def test_link_page_is_trimmed_like_a_paste():
    """링크로 읽은 페이지도 메뉴·추천 공고를 걷어 낸다."""
    page = "로그인\n" + POSTING + "이 회사의 다른 공고\n" + "마케팅 담당자\n합격보상금\n" * 4
    rep = _client(_page(page)).post("/api/analyze", json={"url": "https://jobs.example.com/1"}).json()
    assert not any("마케팅" in t for t in _texts(rep))
    assert any("공고 페이지에서 메뉴" in n for n in rep["notices"])


def test_link_without_body_stops_before_analysis(monkeypatch):
    def never(*a, **k):
        raise AssertionError("본문이 없으면 분석을 시작하지 않는다")

    monkeypatch.setattr(pipeline, "analyze", never)
    for page in ("홈\n채용\n로그인", "자격 요건\n경력\n5년 이상\n대졸"):
        r = _client(_page(page)).post("/api/analyze", json={"text": "https://jobs.example.com/1"})
        assert r.status_code == 422, page
        assert r.json()["need_text"] and r.json()["field"] == "posting" and "PDF로 저장" in r.json()["error"]


SARAMIN = "https://www.saramin.co.kr/zf_user/jobs/relay/view?view_type=list&rec_idx=12345&t_ref=x#seq=0"
SARAMIN_DETAIL = "https://www.saramin.co.kr/zf_user/jobs/relay/view-detail?rec_idx=12345"


def test_body_url_for_script_loaded_board():
    from jdlens.intake.source import posting_body_url

    assert posting_body_url(SARAMIN) == SARAMIN_DETAIL
    assert posting_body_url("https://m.saramin.co.kr/zf_user/jobs/view?rec_idx=7") == SARAMIN_DETAIL.replace("12345", "7")
    for other in (SARAMIN_DETAIL, "https://www.saramin.co.kr/zf_user/jobs/view?xrec_idx=7",
                  "https://saramin.co.kr.example.com/zf_user/jobs/view?rec_idx=7",
                  "https://jobs.example.com/?next=https://www.saramin.co.kr/zf_user/jobs/view?rec_idx=7"):
        assert posting_body_url(other) is None, other


def _site(pages: dict[str, tuple[str, str | None, str | None]]):
    seen: list[str] = []

    def fetch(url: str) -> FetchResult:
        seen.append(url)
        text, title, error = pages.get(url, ("", None, "없음"))
        return FetchResult(url=url, final_url=url, fetched_at=datetime.now(timezone.utc), title=title,
                           text=text, error=error)

    fetch.seen = seen  # type: ignore[attr-defined]
    return fetch


def test_board_link_reads_body_url_and_keeps_given_link():
    fetch = _site({SARAMIN: ("홈\n채용\n로그인", "배치 플랫폼 엔지니어 - 사람인", None), SARAMIN_DETAIL: (POSTING, "채용공고 상세", None)})
    r = _client(fetch).post("/api/analyze", json={"text": SARAMIN})
    assert r.status_code == 200, r.text
    rep = r.json()
    assert fetch.seen == [SARAMIN_DETAIL, SARAMIN]
    assert rep["posting"]["source_url"] == SARAMIN and rep["posting"]["title"] == "배치 플랫폼 엔지니어 - 사람인"
    assert any("재시도 규칙" in t for t in _texts(rep))


def test_board_link_falls_back_when_body_url_fails():
    fetch = _site({SARAMIN: (POSTING, "공고", None)})
    r = _client(fetch).post("/api/analyze", json={"url": SARAMIN})
    assert r.status_code == 200, r.text
    assert fetch.seen == [SARAMIN_DETAIL, SARAMIN]


def test_link_to_headingless_posting_still_analyzed():
    page = "\n".join(["Python으로 백엔드 서비스를 개발한 경험이 있는 분", "Docker와 Kubernetes로 배포해 본 경험",
                      "Linux 서버 운영 경험", "AWS 클라우드 환경 운영 경험"])
    r = _client(_page(page)).post("/api/analyze", json={"text": "https://jobs.example.com/1"})
    assert r.status_code == 200 and pipeline.NO_BODY_HINT_URL in r.json()["notices"]


# ------------------------------------------------------------------ 파일 읽기


def test_unreadable_files_name_the_file_and_box():
    c = _client()
    cases = [("공고.pdf", _pdf(1, b"q Q\n"), 422, "글자가 들어 있지 않은"), ("공고.png", b"x", 415, "이미지"),
             ("공고.docx", b"PK..", 422, "Word"), ("공고.txt", b"  \n", 422, "비어"), ("공고", b"x", 415, "지원하지")]
    for name, data, status, why in cases:
        for field, box in (("posting_file", "posting"), ("files", "materials")):
            extra = {} if box == "posting" else {"text": POSTING}
            r = _upload(c, [(field, (name, data, ""))], **extra)
            body = r.json()
            assert r.status_code == status and why in body["error"], (name, body)
            assert body["field"] == box and body["file"] == name


def test_docx_is_bounded_and_rejects_entities(monkeypatch):
    evil = f'<!DOCTYPE d [<!ENTITY a "x">]><w:document xmlns:w="{W}"><w:p><w:t>&a;</w:t></w:p></w:document>'.encode()
    with pytest.raises(F.FileReadError):
        F.read_docx(_docx("", xml=evil))
    monkeypatch.setattr(F, "DOCX_MAX_XML_BYTES", 10_000)
    with pytest.raises(F.FileReadError) as e:
        F.read_docx(_docx("가" * 20_000))
    assert e.value.status == 413


def test_docx_textbox_is_not_doubled():
    xml = (f'<w:document xmlns:w="{W}" xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"><w:body><w:p>'
           "<mc:AlternateContent><mc:Choice><w:p><w:t>경력 요약</w:t></w:p></mc:Choice>"
           "<mc:Fallback><w:p><w:t>경력 요약</w:t></w:p></mc:Fallback></mc:AlternateContent>"
           "<w:t>배치</w:t><w:tab/><w:t>운영</w:t></w:p></w:body></w:document>").encode()
    assert F.read_docx(_docx("", xml=xml)).text == "경력 요약\n배치 운영"


def test_clean_chars_repairs_pdf_text():
    assert F.clean_chars("주요\x01업무 ﬁle") == "주요 업무 file"
    assert F.clean_chars("한") == "한"


def test_unwrap_joins_only_width_wrapped_lines():
    long = "밤사이 멈춘 배치 작업의 원인을 찾아 같은 장애가 다시 나지 않도록 재시도 규칙과 알림 기준을"
    lines = ["주요 업무", long, "설계하고 문서로 남깁니다", "스케줄러 운영", "Linux 문제 해결 경험"]
    assert F.unwrap_lines(lines) == ["주요 업무", long + " 설계하고 문서로 남깁니다", "스케줄러 운영", "Linux 문제 해결 경험"]
    assert F.unwrap_lines([long, "자격 요건", long, "- 설계하고"]) == [long, "자격 요건", long, "- 설계하고"]
    assert F.unwrap_lines(["Python", "Docker"]) == ["Python", "Docker"]


def test_print_header_footer_dropped_only_for_browser_print():
    head, foot = "26. 12. 16. 오후 8:16 [새벽랩] 배치 엔지니어", "https://jobs.example.com/1 1/2"
    assert F._drop_print_marks([head, "본문", foot]) == (["본문"], "[새벽랩] 배치 엔지니어")
    assert F._drop_print_marks([head, "본문"]) == ([head, "본문"], None)


# ------------------------------------------------------------------ 크기


def test_upload_over_1mb_stays_in_memory(monkeypatch):
    """1MB가 넘는 파일도 받되 임시 파일로 디스크에 쓰지 않는다."""
    import tempfile

    def no_disk(*a, **k):
        raise AssertionError("업로드가 디스크에 쓰였다")

    monkeypatch.setattr(tempfile, "TemporaryFile", no_disk)
    big = _pdf(1, LINE) + b"\n%" + b"0" * (3 * 1024 * 1024)
    r = _upload(_client(), [("files", ("포폴.pdf", big, "application/pdf"))], text=POSTING)
    assert r.status_code == 200, r.text
    assert web_app.MAX_UPLOAD_BYTES > 3 * 1024 * 1024


def test_long_materials_are_clipped_with_a_note():
    r = _upload(_client(max_input_chars=2000),
                [("files", ("긴이력서.txt", (RESUME + "\n").encode() * 100, "text/plain"))], text=POSTING)
    assert r.status_code == 200, r.text
    assert "2,000자까지만" in r.json()["material_sources"][0]["reason"]


# ------------------------------------------------------------------ 링크가 PDF일 때·오래된 인코딩


def _get(ctype: str, body: bytes, **kw) -> FetchResult:
    def h(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, headers={"content-type": ctype}, content=body)

    return fetch_url("https://me.example/cv.pdf", transport=httpx.MockTransport(h),
                     resolver=lambda host: ["93.184.216.34"], **kw)


def test_pdf_link_read_only_when_allowed():
    assert "Python batch automation" in _get("application/pdf", _pdf(2, LINE), allow_pdf=True).text
    assert "콘텐츠" in (_get("application/pdf", _pdf(2, LINE)).error or "")
    assert _get("application/pdf", b"broken", allow_pdf=True).error
    assert "10MB" in (_get("application/pdf", b"0" * (10 * 1024 * 1024 + 1), allow_pdf=True).error or "")


def test_euc_kr_page_without_charset_header():
    html = '<html><head><meta charset="euc-kr"></head><body><h2>주요업무</h2><p>배치 운영</p></body></html>'
    assert "배치 운영" in _get("text/html", html.encode("cp949")).text
