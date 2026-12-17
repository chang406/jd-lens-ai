"""F10·F11 웹 서비스 테스트 (키 없음·외부 네트워크 없음).

URL 수집은 가짜 fetcher를 주입하고, AI 모드는 ReplayProvider로만 돈다.
"""
from __future__ import annotations

import copy
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jdlens.ai.provider import ReplayProvider, ReplayWebTools
from jdlens.config import Settings
from jdlens.intake.fetch import FetchResult
from jdlens.web import app as web_app
from jdlens.web.app import create_app
from jdlens.web.ratelimit import SlidingWindowLimiter, client_key

FIX = Path(__file__).parent / "fixtures"
TEXT_A = (FIX / "posting_synthetic_a.txt").read_text(encoding="utf-8")
HAPPY = json.loads((FIX / "replay" / "pipeline_happy.json").read_text(encoding="utf-8"))
STATIC = Path(web_app.__file__).parent / "static"
MATERIALS = (
    "홍길동 | hong@example.com | 010-1234-5678\n"
    "사내 배치 서버 장애가 반복되어 Python 스크립트로 재시작을 자동화했습니다.\n"
    "Docker로 학습 환경을 묶어 팀원 5명이 같은 환경을 쓰도록 했습니다.\n"
    "장애 대응 기록을 위키에 정리했습니다.\n"
)


def _fetch_ok(url: str) -> FetchResult:
    return FetchResult(url=url, final_url=url, fetched_at=datetime.now(timezone.utc),
                       title="[한빛AI] ML 플랫폼 엔지니어", text=TEXT_A)


def _fetch_fail(url: str) -> FetchResult:
    return FetchResult(url=url, fetched_at=datetime.now(timezone.utc), error="허용되지 않는 스킴: file")


def _client(settings: Settings | None = None, **kw) -> TestClient:
    settings = settings or Settings(rate_limit_per_min=1000)
    kw.setdefault("fetcher", _fetch_ok)
    return TestClient(create_app(settings, **kw), raise_server_exceptions=False)


@pytest.fixture
def client() -> TestClient:
    return _client()


def _analyze(client: TestClient, **body):
    payload = {"want_proposals": True, "want_trends": False}
    payload.update(body)
    return client.post("/api/analyze", json=payload)


# ------------------------------------------------------------------ 기본


def test_healthz_basic(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "mode": "basic", "version": "1.0.0", "dev": False}


def test_healthz_ai_when_key_set():
    c = _client(Settings(anthropic_api_key="sk-test", rate_limit_per_min=1000))
    assert c.get("/healthz").json()["mode"] == "ai"


def test_index_and_static(client):
    r = client.get("/")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    assert "/static/app.js" in r.text and "회사 공식 입장이 아니며" in r.text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/style.css").status_code == 200


def test_browser_never_mixes_old_script_with_new_page(client):
    """새 index.html에 캐시된 옛 app.js가 붙으면 초기화가 멈춰 '모드 확인 중'에 머문다."""
    html = client.get("/").text
    for name in ("app.js", "style.css"):
        m = re.search(r'"(/static/' + re.escape(name) + r'\?v=[0-9a-f]{12})"', html)
        assert m and client.get(m.group(1)).headers["cache-control"] == "no-cache"
    assert client.get("/").headers["cache-control"] == "no-cache"


def test_security_headers(client):
    for path in ("/", "/healthz", "/static/app.js"):
        h = client.get(path).headers
        assert h["x-content-type-options"] == "nosniff"
        assert h["referrer-policy"] == "no-referrer"
        assert h["x-frame-options"] == "DENY"
        csp = h["content-security-policy"]
        assert "default-src 'self'" in csp and "script-src 'self'" in csp
        assert "unsafe-inline" not in csp
        assert "access-control-allow-origin" not in h
    r = client.post("/api/analyze", json={})
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["x-frame-options"] == "DENY"


def test_no_cors(client):
    r = client.options("/api/analyze", headers={"Origin": "https://evil.example",
                                                "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in r.headers


def test_index_has_no_inline_script():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    for m in re.finditer(r"<script\b[^>]*>(.*?)</script>", html, re.S):
        assert "src=" in m.group(0) and m.group(1).strip() == ""
    assert not re.search(r"\son[a-z]+=", html)  # 인라인 이벤트 핸들러 금지
    assert "style=" not in html  # CSP style-src 'self'


def test_js_never_uses_innerhtml():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert bad not in js


def test_ui_never_shows_scores():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert ".score" not in js
    assert "합격" not in js


# ------------------------------------------------------------------ 분석 (실제 파이프라인)


def test_analyze_text_basic_without_materials(client):
    r = _analyze(client, text=TEXT_A)
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["mode"] == "basic"
    assert rep["materials"] is None and rep["diagnoses"] == []
    assert rep["posting"]["sentences"]
    assert len(rep["judgements"]) == len(rep["posting"]["sentences"])
    assert rep["signals"], "합성 공고 A에는 신호가 있어야 함"
    ids = {s["sent_id"] for s in rep["posting"]["sentences"]}
    assert all(sid in ids for s in rep["signals"] for sid in s["sent_ids"])
    assert len(rep["proposals"]) == 2
    assert all(len(p["minimum"]) >= 2 and p["extension"] and "weeks" not in p for p in rep["proposals"])


def test_analyze_text_basic_with_materials(client):
    r = _analyze(client, text=TEXT_A, materials=MATERIALS)
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["mode"] == "basic"
    lines = rep["materials"]["lines"]
    blob = json.dumps(rep, ensure_ascii=False)
    assert "hong@example.com" not in blob and "010-1234-5678" not in blob
    assert rep["diagnoses"] and rep["coverage"] is not None
    line_ids = {ln["line_id"] for ln in lines}
    for d in rep["diagnoses"]:
        if d["verdict"] in ("proven", "partial"):
            assert d["line_ids"] and set(d["line_ids"]) <= line_ids
    assert len(rep["proposals"]) == 2


def test_analyze_without_proposals(client):
    rep = _analyze(client, text=TEXT_A, want_proposals=False).json()
    assert rep["proposals"] == []


def test_trends_in_basic_mode_gives_notice(client):
    rep = _analyze(client, text=TEXT_A, want_trends=True).json()
    assert rep["mode"] == "basic" and rep["facts"] == []
    assert rep["notices"]


def test_analyze_requires_exactly_one_input(client):
    assert _analyze(client).status_code == 400
    r = _analyze(client, text=TEXT_A, url="https://example.com/job")
    assert r.status_code == 400 and "하나만" in r.json()["error"]
    assert _analyze(client, text="   ").status_code == 400


def test_analyze_validation_error_does_not_echo_input(client):
    r = _analyze(client, text="비밀 자료 SECRET123", want_proposals="SECRET123-아님")
    assert r.status_code == 422
    assert "SECRET123" not in r.text
    assert r.json()["error"]


# ------------------------------------------------------------------ URL


def test_analyze_url_success():
    seen: list[str] = []

    def fetcher(url: str) -> FetchResult:
        seen.append(url)
        return _fetch_ok(url)

    c = _client(fetcher=fetcher)
    r = _analyze(c, url="https://jobs.example.com/123")
    assert r.status_code == 200, r.text
    rep = r.json()
    assert seen == ["https://jobs.example.com/123"]
    assert rep["posting"]["source_url"] == "https://jobs.example.com/123"
    assert rep["posting"]["title"] == "[한빛AI] ML 플랫폼 엔지니어"
    assert rep["posting"]["fetched_at"]


def test_analyze_url_fetch_error_needs_text():
    c = _client(fetcher=_fetch_fail)
    r = _analyze(c, url="file:///etc/passwd")
    assert r.status_code == 422
    body = r.json()
    assert body["need_text"] is True and "붙여넣" in body["error"]


def test_analyze_url_empty_body_needs_text():
    def empty(url: str) -> FetchResult:
        return FetchResult(url=url, fetched_at=datetime.now(timezone.utc), text="  ")

    r = _analyze(_client(fetcher=empty), url="https://jobs.example.com/1")
    assert r.status_code == 422 and r.json()["need_text"] is True


def test_analyze_url_fetch_disabled():
    called: list[str] = []
    c = _client(Settings(allow_fetch=False, rate_limit_per_min=1000), fetcher=lambda u: called.append(u))
    r = _analyze(c, url="https://jobs.example.com/1")
    assert r.status_code == 400 and r.json()["need_text"] is True
    assert "붙여넣" in r.json()["error"]
    assert called == []


# ------------------------------------------------------------------ 크기 제한


def test_text_too_long_413():
    c = _client(Settings(max_input_chars=500, rate_limit_per_min=1000))
    r = _analyze(c, text="가" * 501)
    assert r.status_code == 413 and "500" in r.json()["error"]


def test_materials_too_long_413():
    c = _client(Settings(max_input_chars=2000, rate_limit_per_min=1000))
    r = _analyze(c, text=TEXT_A[:1500], materials="나" * 2001)
    assert r.status_code == 413


def test_body_over_cap_413(client):
    r = client.post("/api/analyze", content=b"x" * (web_app.MAX_JSON_BYTES + 1),
                    headers={"content-type": "application/json"})
    assert r.status_code == 413


def test_question_too_long(client):
    posting = _analyze(client, text=TEXT_A).json()["posting"]
    r = client.post("/api/chat", json={"posting": posting, "question": "가" * 501})
    assert r.status_code == 413


# ------------------------------------------------------------------ 속도 제한


def test_rate_limit_429():
    c = _client(Settings(rate_limit_per_min=3))
    codes = [c.post("/api/analyze", json={}).status_code for _ in range(4)]
    assert codes[:3] == [400, 400, 400]
    assert codes[3] == 429
    r = c.post("/api/analyze", json={})
    assert r.status_code == 429 and "요청이 너무 많습니다" in r.json()["error"]
    assert int(r.headers["retry-after"]) >= 1
    # /healthz·화면은 제한 대상이 아님
    assert c.get("/healthz").status_code == 200
    assert c.get("/").status_code == 200


def test_rate_limit_xff_ignored_without_trust(monkeypatch):
    monkeypatch.delenv("JDLENS_TRUST_PROXY", raising=False)
    c = _client(Settings(rate_limit_per_min=1))
    assert c.post("/api/analyze", json={}, headers={"X-Forwarded-For": "1.1.1.1"}).status_code == 400
    assert c.post("/api/analyze", json={}, headers={"X-Forwarded-For": "2.2.2.2"}).status_code == 429


def test_rate_limit_xff_when_trusted(monkeypatch):
    monkeypatch.setenv("JDLENS_TRUST_PROXY", "true")
    c = _client(Settings(rate_limit_per_min=1))
    assert c.post("/api/analyze", json={}, headers={"X-Forwarded-For": "1.1.1.1"}).status_code == 400
    assert c.post("/api/analyze", json={}, headers={"X-Forwarded-For": "2.2.2.2"}).status_code == 400
    assert c.post("/api/analyze", json={}, headers={"X-Forwarded-For": "9.9.9.9, 2.2.2.2"}).status_code == 429


def test_sliding_window_unit():
    now = [0.0]
    lim = SlidingWindowLimiter(2, 60.0, clock=lambda: now[0], max_keys=2)
    assert lim.hit("a")[0] and lim.hit("a")[0]
    ok, retry = lim.hit("a")
    assert not ok and retry == pytest.approx(60.0)
    now[0] = 60.5
    assert lim.hit("a")[0]
    lim.hit("b"), lim.hit("c")  # 키 상한 2 → 가장 오래된 키를 버린다
    assert len(lim._hits) == 2
    assert client_key("10.0.0.1", "1.1.1.1", False) == "10.0.0.1"
    assert client_key("10.0.0.1", "1.1.1.1, 3.3.3.3", True) == "3.3.3.3"
    assert client_key(None, None, True) == "unknown"


# ------------------------------------------------------------------ 대화


def test_chat_basic(client):
    posting = _analyze(client, text=TEXT_A).json()["posting"]
    r = client.post("/api/chat", json={"posting": posting, "question": "장애 대응을 어떻게 하나요?"})
    assert r.status_code == 200, r.text
    ans = r.json()
    assert ans["answered_by"] == "engine"
    ids = {s["sent_id"] for s in posting["sentences"]}
    assert set(ans["sent_ids"]) <= ids
    assert ans["found"] is True and ans["sent_ids"]


def test_chat_not_in_posting(client):
    posting = _analyze(client, text=TEXT_A).json()["posting"]
    ans = client.post("/api/chat", json={"posting": posting, "question": "연봉은 얼마인가요?"}).json()
    assert ans["found"] is False or ans["sent_ids"] == [] or "없" in ans["answer"]


def test_chat_rejects_bad_input(client):
    assert client.post("/api/chat", json={"question": "x"}).status_code == 422
    posting = _analyze(client, text=TEXT_A).json()["posting"]
    assert client.post("/api/chat", json={"posting": posting, "question": "  "}).status_code == 400


# ------------------------------------------------------------------ Markdown


def test_report_md_download(client):
    rep = _analyze(client, text=TEXT_A, materials=MATERIALS).json()
    r = client.post("/api/report.md", json={"report": rep})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/markdown")
    assert "attachment" in r.headers["content-disposition"]
    assert rep["signals"][0]["name"] in r.text
    assert "hong@example.com" not in r.text


def test_report_md_rejects_invalid(client):
    assert client.post("/api/report.md", json={"report": {"mode": "basic"}}).status_code == 422


# ------------------------------------------------------------------ 업로드


def test_upload_txt_file(client):
    r = client.post(
        "/api/analyze/upload",
        data={"text": TEXT_A, "materials": "Kubernetes로 서비스를 배포했습니다.",
              "want_proposals": "true", "want_trends": "false"},
        files=[("files", ("resume.txt", MATERIALS.encode("utf-8"), "text/plain"))],
    )
    assert r.status_code == 200, r.text
    rep = r.json()
    texts = [ln["text"] for ln in rep["materials"]["lines"]]
    assert any("Kubernetes로 서비스를 배포" in t for t in texts)
    assert any("resume.txt" in t for t in texts)
    assert any("재시작을 자동화" in t for t in texts)
    assert "hong@example.com" not in json.dumps(rep, ensure_ascii=False)
    assert rep["diagnoses"]


def test_upload_cp949_md(client):
    r = client.post("/api/analyze/upload", data={"text": TEXT_A},
                    files=[("files", ("포폴.md", "Docker 환경 표준화".encode("cp949"), "text/markdown"))])
    assert r.status_code == 200
    assert any("Docker 환경 표준화" in ln["text"] for ln in r.json()["materials"]["lines"])


def test_upload_without_files_url(client):
    r = client.post("/api/analyze/upload", data={"url": "https://jobs.example.com/1"})
    assert r.status_code == 200 and r.json()["materials"] is None


def test_upload_rejects_other_types(client):
    r = client.post("/api/analyze/upload", data={"text": TEXT_A},
                    files=[("files", ("x.hwp", b"HWP..", "application/octet-stream"))])
    assert r.status_code == 415
    assert r.json()["field"] == "materials" and r.json()["file"] == "x.hwp" and "PDF로 저장" in r.json()["error"]


def test_upload_pdf_unavailable(client, monkeypatch):
    monkeypatch.setattr("jdlens.intake.files.pdf_available", lambda: False)
    r = client.post("/api/analyze/upload", data={"text": TEXT_A},
                    files=[("files", ("cv.pdf", b"%PDF-1.4", "application/pdf"))])
    assert r.status_code == 415 and "PDF" in r.json()["error"]


def test_upload_broken_pdf(client):
    pytest.importorskip("pypdf")
    r = client.post("/api/analyze/upload", data={"text": TEXT_A},
                    files=[("files", ("cv.pdf", b"not a pdf", "application/pdf"))])
    assert r.status_code == 422


def test_upload_too_big(client):
    r = client.post("/api/analyze/upload", data={"text": TEXT_A},
                    files=[("files", ("big.txt", b"a" * web_app.MAX_UPLOAD_BYTES, "text/plain"))])
    assert r.status_code == 413


# ------------------------------------------------------------------ 오류·AI 모드


def test_internal_error_is_generic(monkeypatch, client):
    from jdlens import pipeline

    def boom(*a, **k):
        raise RuntimeError("secret traceback detail /etc/passwd")

    monkeypatch.setattr(pipeline, "analyze", boom)
    r = _analyze(client, text=TEXT_A)
    assert r.status_code == 500
    assert "secret" not in r.text and "Traceback" not in r.text
    assert "오류" in r.json()["error"]


def test_logs_do_not_contain_bodies(client, caplog):
    caplog.set_level("INFO", logger="jdlens.web")
    _analyze(client, text=TEXT_A, materials=MATERIALS)
    logged = " ".join(r.getMessage() for r in caplog.records)
    assert "/api/analyze" in logged and "mode=basic" in logged
    assert "hong@example.com" not in logged and "재시작" not in logged


class _ReplayAI(ReplayProvider):
    """ReplayProvider + ReplayWebTools (실제 AnthropicProvider처럼 웹 도구도 가진 공급자)."""

    def __init__(self) -> None:
        super().__init__(copy.deepcopy(HAPPY))
        self._web = ReplayWebTools.from_fixture(copy.deepcopy(HAPPY))

    def web_search(self, query: str, domains=None) -> list[dict]:
        return self._web.web_search(query, domains)

    def fetch_page(self, url: str) -> dict:
        return self._web.fetch_page(url)


def test_ai_mode_with_replay_provider():
    made: list[_ReplayAI] = []

    def factory(settings: Settings) -> _ReplayAI:
        made.append(_ReplayAI())
        return made[-1]

    c = _client(Settings(anthropic_api_key="sk-test", rate_limit_per_min=1000), provider_factory=factory)
    r = _analyze(c, text=TEXT_A, materials=MATERIALS, want_trends=True, company="한빛AI")
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["mode"] == "ai"
    assert any(s["named_by"] == "ai" for s in rep["signals"])
    assert rep["usage"]["llm_calls"] >= 1
    assert "trends" in made[0].tasks_called()
    # 대화도 AI 공급자를 거친다
    ans = c.post("/api/chat", json={"posting": rep["posting"], "question": "장애 대응을 어떻게 하나요?"}).json()
    assert set(ans["sent_ids"]) <= {s["sent_id"] for s in rep["posting"]["sentences"]}


def test_basic_mode_when_factory_returns_none():
    c = _client(provider_factory=lambda s: None)
    assert _analyze(c, text=TEXT_A).json()["mode"] == "basic"


# ------------------------------------------------------------------ 검토 반영 (화면·한도·파일 이름)


def test_chat_has_its_own_rate_bucket():
    c = _client(Settings(rate_limit_per_min=1))
    assert c.post("/api/analyze", json={}).status_code == 400
    assert c.post("/api/analyze", json={}).status_code == 429
    # 분석 한도가 찼어도 대화는 따로 센다 (분석의 3배)
    codes = [c.post("/api/chat", json={"question": "x"}).status_code for _ in range(4)]
    assert codes[:3] == [422, 422, 422]
    assert codes[3] == 429


def test_rate_limit_reply_has_wait_seconds():
    c = _client(Settings(rate_limit_per_min=1))
    c.post("/api/analyze", json={})
    r = c.post("/api/analyze", json={})
    secs = int(r.headers["retry-after"])
    body = r.json()
    assert body["retry_after"] == secs and f"{secs}초" in body["error"]


def _report_with(title: str | None, first: str = "공고 첫 문장입니다."):
    from jdlens.models import Posting, Report, Sentence

    return Report(
        mode="basic", generated_at=datetime(2026, 12, 13, 9, 0, tzinfo=timezone.utc),
        posting=Posting(title=title, sentences=[Sentence(sent_id="intro-1", section="intro", text=first)]),
        judgements=[], signals=[],
    )


def test_md_filenames_slug_and_fallback():
    assert web_app.md_filenames(_report_with("Senior ML Engineer (Platform)"))[0] == \
        "jd-lens-senior-ml-engineer-platform-20261213.md"
    ascii_name, utf8_name = web_app.md_filenames(_report_with("데이터 플랫폼 엔지니어"))
    assert ascii_name == "jd-lens-report-20261213.md"
    assert utf8_name == "jd-lens-데이터-플랫폼-엔지니어-20261213.md"
    # 제목이 없으면 첫 문장
    assert web_app.md_filenames(_report_with(None, "AI Infra team / GPU"))[0] == "jd-lens-ai-infra-team-gpu-20261213.md"
    long = web_app.md_filenames(_report_with("x" * 300))[0]
    assert long.startswith("jd-lens-") and len(long) <= len("jd-lens--20261213.md") + 40


def test_report_md_download_filename(client):
    rep = _analyze(client, url="https://jobs.example.com/123").json()
    r = client.post("/api/report.md", json={"report": rep})
    cd = r.headers["content-disposition"]
    day = rep["generated_at"][:10].replace("-", "")
    assert f'filename="jd-lens-ai-ml-{day}.md"' in cd
    assert "filename*=UTF-8''jd-lens-" in cd
    assert cd.isascii()


def test_index_has_one_box_for_text_link_and_file():
    """A41: 공고와 내 자료 모두 상자 하나로 글·링크·파일을 받는다. 방식을 고르는 탭은 없다."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    dialog = html.split('<dialog id="analysis-dialog"', 1)[1].split('</dialog>', 1)[0]
    assert 'role="tab"' not in dialog
    for which in ("posting", "materials"):
        for part in ("box", "text", "files", "pick", "input", "error", "kind"):
            assert f'id="{which}-{part}"' in html, (which, part)
        assert f'setupBox("{which}")' in js
        # 브라우저 기본 파일 칸은 보이지 않게 두고 버튼·끌어다 놓기로 연다
        assert re.search(r'<input type="file" id="' + which + r'-input" class="visually-hidden"', html)
    for ev in ('"dragover"', '"drop"', '"paste"'):
        assert ev in js
    assert '<dialog id="analysis-dialog"' in html and 'id="demo-posting"' in html
    assert 'id="posting-step"' in html and 'id="materials-step" class="wizard-step" hidden' in html
    assert 'id="gates-card"' in html and "지원 전에 확인하세요" in html


def test_trust_notices_stay_on_screen():
    """가리는 범위와 점수 미표시 안내는 화면 개편 때도 빠지지 않는다."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    step = html.split('id="materials-step"', 1)[1].split("</section>", 1)[0]
    assert "개인정보 중 전화번호와 이메일은 가려지고, 입력한 자료는 서버에 저장하지 않습니다." in step
    footer = html.split('<footer class="site-footer', 1)[1]
    assert "점수나 합격 가능성은 보여 드리지 않습니다." in footer


def test_company_option_in_open_options_and_starts_off():
    """회사 알아보기는 분석 옵션 안에 있고(내 자료 단계에서 옵션은 펼쳐져 있다), 비용이 들어 기본은 꺼져 있다."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    step = html.split('id="materials-step"', 1)[1].split("</section>", 1)[0]
    fold = step.split('<details id="wizard-options" class="wizard-options">', 1)[1].split("</details>", 1)[0]
    assert 'id="opt-trends"' in fold and 'id="company-row"' in fold and 'id="opt-proposals"' in fold
    assert fold.index('id="opt-proposals"') < fold.index('id="opt-trends"')  # 비용이 드는 옵션은 뒤에
    assert '$("wizard-options").open = true' in js
    assert "checked" not in re.search(r'<input[^>]*id="opt-trends"[^>]*>', step).group()


def test_results_show_one_panel_at_a_time():
    """결과를 핵심 탭에서 시작하며 다운로드와 대화는 별도 컨트롤이다."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert html.index('id="result-brief"') < html.index('id="signals-card"')
    for name in ("overview", "gates", "guide", "materials", "proposals", "evidence", "trends", "notices"):
        assert f'role="tab" aria-controls="panel-{name}"' in html
        panel = re.search(r'<div id="panel-' + name + r'"[^>]*>', html).group()
        assert 'role="tabpanel"' in panel and ('hidden' in panel) == (name != 'overview')
    assert '<details id="downloads-fold"' in html.split('<header class="results-head">')[1].split('</header>')[0]
    assert 'id="chat-card" class="chat-popup" role="dialog"' in html
    assert "selectResultTab(" in js and "reveal(target)" in js
    assert "report.brief" in js
    assert 'show($("landing"), false);' in js


def test_js_uses_evidence_wording_not_proven():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "증명됨" not in js and all(w in js for w in ("내 자료에 있음", "일부만 있음", "내 자료에 없음"))
    assert "0개 중" not in js
    for key in ("requirement_checks", "gates", "looks_like_posting", "Retry-After", "← 신호로 돌아가기", "근거 더 보기"):
        assert key in js


def test_css_guards_mobile_overflow():
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    assert re.search(r"\.analysis-dialog \{[^}]*width: min\(560px, calc\(100% - 32px\)\)", css)
    assert re.search(r"\.source-box textarea \{[^}]*resize: none", css)
    assert "max-width: 100%" in css
    assert "--info: #4b5563" in css


def test_clear_and_new_analysis_controls_exist():
    """샘플을 채운 뒤 한 번에 지우는 버튼과, 결과까지 비우는 '새로 분석' 버튼 (사용자 의견 반영)."""
    from pathlib import Path

    static = Path(__file__).resolve().parents[1] / "jdlens" / "web" / "static"
    html = (static / "index.html").read_text(encoding="utf-8")
    js = (static / "app.js").read_text(encoding="utf-8")
    assert 'id="clear-btn"' in html and "입력 모두 지우기" in html
    assert 'id="new-btn"' in html and "새로 분석" in html
    assert '$("clear-btn").addEventListener("click", clearInputs)' in js
    assert '$("new-btn").addEventListener("click", resetAll)' in js
    for field in ("posting-text", "materials-text"):
        assert f'$("{field}").value = ""' in js
    assert "state.files = { posting: [], materials: [] };" in js


def test_proposal_steps_have_no_weeks_selector():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "opt-weeks" not in html and "prep_weeks" not in js and "주차" not in js
    assert "최소 버전" in js and "확장" in js


def test_usage_card_only_in_dev_mode(monkeypatch):
    """사용량은 개발자용: JDLENS_DEV_MODE일 때만 healthz가 dev=true (A18)."""
    from fastapi.testclient import TestClient

    from jdlens.config import Settings
    from jdlens.web.app import create_app
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert 'report.mode === "ai" && state.dev' in js
    assert TestClient(create_app(Settings(dev_mode=True))).get("/healthz").json()["dev"] is True
    assert Settings.from_env({"JDLENS_DEV_MODE": "true"}).dev_mode is True
    assert Settings.from_env({}).dev_mode is False


def test_result_summary_and_onepager():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    for id_ in ("result-brief", "brief-points", "pdf-btn", "onepager"):
        assert f'id="{id_}"' in html, id_
    assert 'id="dash-comp"' not in html and "sentText(report, id)" in js
    assert "공고 원문" in js and "window.print()" in js and "op-do" in js
    assert "/api/" not in js.split("function buildOnepager")[1].split("function onPdf")[0]  # 한 장 요약은 서버·AI 호출 없음
    assert "@media print" in css and "body.print-onepager" in css


def test_evidence_groups_and_original_folded():
    """근거 문장 모아 보기: 신호·걸림 조건별 근거만, 원문 전체는 따로 접힘 (A21)."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert 'id="evidence-groups"' in html and 'id="original-fold"' in html and "원문 전체 보기" in html
    assert html.index('id="evidence-groups"') < html.index('id="sentence-map"')
    assert re.search(r'<details[^>]*id="original-fold"[^>]*\bopen\b', html) is None
    assert "HEADING_LIKE.test(t)" in js  # 소제목 줄은 근거 묶음에 넣지 않는다


def test_signal_cards_lead_with_meaning_and_fold_evidence() -> None:
    js = (Path(web_app.__file__).parent / "static" / "app.js").read_text(encoding="utf-8")
    assert "AI 이름" not in js
    assert "guideLines(s)" in js and "evidence-fold" in js and "근거 보기 (" in js



# ------------------------------------------------------------------ 내 자료 링크 읽기 (A24)

PORTFOLIO_BODY = "\n".join([
    "사내 배치 서버 장애가 반복되어 Python 스크립트로 재시작을 자동화했습니다.",
    "Docker로 학습 환경을 묶어 팀원 5명이 같은 환경을 쓰도록 했습니다.",
    "장애 대응 기록을 위키에 정리하고 신규 입사자 온보딩 문서로 이어 썼습니다.",
    "모니터링 대시보드를 만들어 GPU 사용률 알림을 붙였습니다.",
    "쿠버네티스 위에서 학습 작업 대기열을 운영하며 작업 실패 원인을 주간 회고로 공유했습니다.",
    "사내 실험 플랫폼의 설치 스크립트를 폐쇄망에서도 돌도록 고쳐 설치 시간을 줄였습니다.",
])


def _fetch_portfolio(url: str) -> FetchResult:
    now = datetime.now(timezone.utc)
    if "portfolio" in url:
        return FetchResult(url=url, final_url=url, fetched_at=now, title="내 포트폴리오", text=PORTFOLIO_BODY)
    if "short" in url:
        return FetchResult(url=url, final_url=url, fetched_at=now, title="Notion", text="Loading…")
    if "down" in url:
        return FetchResult(url=url, fetched_at=now, error="연결 실패")
    return _fetch_ok(url)


def test_material_url_is_read_and_reported() -> None:
    c = _client(fetcher=_fetch_portfolio)
    r = _analyze(c, text=TEXT_A, materials="https://me.example/portfolio").json()
    rep = r.get("report", r)
    src = rep["material_sources"]
    assert [(s["kind"], s["status"]) for s in src] == [("url", "read")]
    assert src[0]["title"] == "내 포트폴리오" and src[0]["chars"] == len(PORTFOLIO_BODY)
    texts = [ln["text"] for ln in rep["materials"]["lines"]]
    assert any("Docker로 학습 환경" in t for t in texts)
    assert not any("me.example/portfolio" in t for t in texts)


@pytest.mark.parametrize("url,why", [("https://me.example/short", "읽을 글이 거의 없어요"),
                                     ("https://me.example/down", "페이지를 열지 못했어요")])
def test_material_url_failure_is_not_silent(url: str, why: str) -> None:
    c = _client(fetcher=_fetch_portfolio)
    body = _analyze(c, text=TEXT_A, materials=url).json()
    rep = body.get("report", body)
    src = rep["material_sources"]
    assert src[0]["status"] == "failed" and why in src[0]["reason"]
    assert any("포트폴리오 링크를 읽지 못했어요" in n for n in rep["notices"])
    assert rep["materials"] is None  # 링크 문자열을 자료로 착각해 진단하지 않는다


def test_material_text_and_url_mixed() -> None:
    c = _client(fetcher=_fetch_portfolio)
    body = _analyze(c, text=TEXT_A, materials="저는 ML 엔지니어입니다.\nhttps://me.example/down").json()
    rep = body.get("report", body)
    kinds = [(s["kind"], s["status"]) for s in rep["material_sources"]]
    assert kinds == [("text", "read"), ("url", "failed")]
    assert rep["materials"] is not None


def test_material_sources_ui_present() -> None:
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert 'id="material-sources"' in html and "한 줄에 하나씩" in html
    assert "renderMaterialSources(report)" in js and "읽지 못함" in js


def test_analyze_full_page_paste_is_trimmed_and_name_free(client):
    """A34·A35: 페이지 전체 복붙 → 메뉴·추천 공고를 빼고, 추천 문구의 이름은 응답 어디에도 없다."""
    page = (FIX / "capture_synthetic_page.txt").read_text(encoding="utf-8")
    r = _analyze(client, text=page)
    assert r.status_code == 200, r.text
    rep = r.json()
    assert "김가명" not in r.text
    texts = " ".join(s["text"] for s in rep["posting"]["sentences"])
    assert "GPU 클러스터" in texts and "백엔드 개발자" not in texts
    assert rep["posting"]["meta"]["dropped_lines"] > 0
    assert any("줄을 빼고" in n for n in rep["notices"])


def test_emphasis_rules():
    """강조 규칙 (A38): 헤드라인 신호 이름 형광펜, 원문 인용은 한 모양, 할 일은 형광펜 대신 먹선, 옮긴 문장은 테두리만."""
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    rules = css.split("강조 규칙 (DECISION A38)")[1]
    assert "markedHeadline(b.headline" in js
    # 상세 근거와 대화 인용은 공통 서식을 사용한다.
    assert js.count('className: "src-quote"') >= 3 and "chip-sent src-quote" in js
    assert ".src-quote" in rules and "border-left" in rules.split(".src-quote, ")[1].split("}")[0]
    # 할 일 문장에는 형광펜(그라데이션)을 쓰지 않는다
    action = rules.split(".sig-guide .dd-action {")[1].split("}")[0]
    assert "background: none" in action and "gradient" not in action
    # 원문 위치로 옮긴 문장은 채움 없이 테두리만
    # 원문 위치로 옮긴 동안은 나머지 원문 형광펜을 끄고 흐리게, 옮긴 문장만 테두리로 (노란 채움 없음)
    target = rules.split(".sentence.hl {")[1].split("}")[0]
    assert "marker" not in target and "box-shadow" in target
    assert "#sentence-map.focusing .sentence:not(.hl)" in rules
    assert 'classList.add("focusing")' in js and 'classList.remove("focusing")' in js



def test_clipboard_link_offer():
    """복사한 링크 붙여넣기 제안: 권한이 있을 때만 미리 읽고, 클립보드 글은 서버로 보내지 않는다."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    for which in ("posting", "materials"):
        for part in ("clip", "clip-text", "clip-use", "clip-close"):
            assert f'id="{which}-{part}"' in html, (which, part)
    peek = js.split("function peekClipboard")[1].split("function pasteLink")[0]
    assert '"clipboard-read"' in peek and 'st !== "granted"' in peek
    assert peek.index('st !== "granted"') < peek.index("readText")  # 권한 확인이 먼저
    clip_code = js.split("var clip = ")[1].split("function guardWindowDrop")[0]
    assert "/api/" not in clip_code and "fetch(" not in clip_code and "console." not in clip_code
    assert 'addEventListener("focus"' in clip_code and "visibilitychange" in clip_code


def test_link_paste_advances_and_company_folds():
    """공고 칸에 링크만 붙여넣으면 내 자료 단계로, 그 단계는 옵션을 펼쳐 두고 회사 칸은 접어 둔다."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    adv = js.split("function advanceOnLink")[1].split("function guardWindowDrop")[0]
    assert "clipLink(value)" in adv and '$("posting-text").value !== value' in adv and 'setWizardStep("materials")' in adv
    assert 'setTimeout(advanceOnLink, 0)' in js and '$("wizard-options").open = true' in js
    fields = html.split('id="company-fields"', 1)[1].split("</div>", 1)[0]
    assert re.match(r'\s*hidden>', fields) and 'id="opt-company"' in fields and 'id="opt-company-url"' in fields
    assert 'id="company-edit"' in html and "function fixCompany" in js and "회사 바꾸기" in js


def test_chat_starters_render_as_buttons():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    body = js.split("function renderStarters")[1].split("function setChatOpen")[0]
    assert "chat_starters" in body and 'log.querySelector(".msg")' in body and "requestSubmit" in body


def test_capture_is_offered_only_in_ai_mode():
    """캡처 이미지는 AI만 읽는다 (A60): 기본 화면 문구는 캡처를 권하지 않고, AI 모드에서만 덧붙인다."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "캡처" not in html.split('id="posting-text"')[1].split(">")[0]
    assert 'id="posting-kinds">PDF, DOCX, TXT, MD · 1개<' in html
    assert '(ai ? ", 캡처 이미지" : "")' in js and 'state.mode !== "ai") return "캡처 이미지는 AI 모드에서만' in js
