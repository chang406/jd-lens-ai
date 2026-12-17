"""이미지로 된 PDF 읽기(A44)와 모드 표시(A45). 키·네트워크 없음: AI는 ReplayProvider로만 돈다."""
from __future__ import annotations

import copy
import io
import json
import threading
from pathlib import Path
from types import SimpleNamespace as NS

import pypdf
import pytest
from fastapi.testclient import TestClient
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, NumberObject
from test_security import LINE, _pdf

from jdlens.ai import prompts
from jdlens.ai import transcribe as T
from jdlens.ai.provider import AnthropicProvider, ReplayProvider
from jdlens.config import Settings
from jdlens.intake.files import FileReadError, NoTextError, read_pdf
from jdlens.web.app import create_app

FIX = Path(__file__).parent / "fixtures"
POSTING = (FIX / "posting_synthetic_a.txt").read_text(encoding="utf-8")
HAPPY = json.loads((FIX / "replay" / "pipeline_happy.json").read_text(encoding="utf-8"))
AI = Settings(anthropic_api_key="sk-test", rate_limit_per_min=1000)


def image_pdf(*sizes: tuple[int, int], text: bytes = b"") -> bytes:
    """쪽마다 이미지 하나뿐인 PDF."""
    w = pypdf.PdfWriter()
    for width, height in sizes:
        page = w.add_blank_page(width, height)
        img = DecodedStreamObject()
        img.set_data(b"\x80")
        img.update({NameObject("/Type"): NameObject("/XObject"), NameObject("/Subtype"): NameObject("/Image"),
                    NameObject("/Width"): NumberObject(1), NameObject("/Height"): NumberObject(1),
                    NameObject("/ColorSpace"): NameObject("/DeviceGray"), NameObject("/BitsPerComponent"): NumberObject(8)})
        content = DecodedStreamObject()
        content.set_data(b"q 100 0 0 100 0 0 cm /Im0 Do Q\n" + text)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/XObject"): DictionaryObject({NameObject("/Im0"): w._add_object(img)}),
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): w._add_object(font)})})
        page[NameObject("/Contents")] = w._add_object(content)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


class Maker:
    """조각마다 새 공급자를 만들고 응답을 순서대로 나눠 준다."""

    def __init__(self, *responses, **kw):
        self.responses, self.kw, self.made, self.lock = list(responses), kw, [], threading.Lock()

    def __call__(self, n: int) -> ReplayProvider:
        with self.lock:
            resp = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
            p = ReplayProvider({"transcribe_pdf": resp}, **self.kw)
            self.made.append(p)
            return p


def lines(*xs: str) -> dict:
    return {"lines": list(xs)}


# ------------------------------------------------------------------ 이미지 PDF 알아보기


def test_detects_image_only_and_mostly_image_pdf():
    with pytest.raises(NoTextError):
        read_pdf(image_pdf((600, 400)), 50_000)
    assert read_pdf(image_pdf((600, 400), text=LINE), 50_000).image_based
    assert not read_pdf(_pdf(2, LINE), 50_000).image_based  # 짧아도 이미지가 없으면 글 PDF다


# ------------------------------------------------------------------ 옮겨 적기


def test_tall_page_is_sliced_and_each_slice_is_one_page():
    maker = Maker(lines("배치 재시도 도구를 만들었습니다."))
    got, usage = T.transcribe_pdf(image_pdf((600, 1080)), maker, 50_000)  # 높이/폭 1.8 → 조각 3개
    assert len(maker.made) == usage.llm_calls == 3 and usage.cost_usd > 0
    heights = []
    for p in maker.made:
        reader = pypdf.PdfReader(io.BytesIO(p.calls[0]["pdf"]))
        assert len(reader.pages) == 1
        heights.append(float(reader.pages[0].cropbox.height))
    assert sorted(heights) == pytest.approx([360, 372, 372])  # 마지막 조각만 겹침이 없다
    assert got.read_by == "ai" and got.note is None


def test_join_removes_overlap_but_keeps_real_repeats():
    assert T._join([["가 나 다", "보상표는 데이터로 관리."], ["관리.", "다음 항목"]]) == "가 나 다\n보상표는 데이터로 관리.\n다음 항목"
    assert T._join([["합이 어긋나면 자동"], ["합이 어긋나면 자동 입력을 멈춤"]]) == "합이 어긋나면 자동 입력을 멈춤"
    cut, full = "검산으로 예매한 자리 11건 복구, 합이 어긋나면 자동", "검산으로 애매한 자리 11건 복구, 합이 어긋나면 자동 입력을 멈춤"
    assert T._join([[cut], [full]]) == full
    assert T._join([["도구 A", "도구 B"], ["도구 A"]]) == "도구 A\n도구 B\n도구 A"
    # 긴 문장이 조각 경계에서 잘리면 잘린 줄과 온전한 줄이 90% 넘게 같다: 온전한 쪽을 남긴다 (A60)
    cut = "합성 배치 서버와 사내 학습 클러스터를 함께 운영하며 매주 되풀이되는 장애 점검, 사용량 집계, 주간 보고서 작성 같은 반복 작업은 스크립트나 AI"
    full = cut + " 에이전트로 자동화합니다."
    assert T._join([["앞 줄", cut], [full, "다음 줄"]]) == f"앞 줄\n{full}\n다음 줄"
    assert T._join([["앞 줄", full], [cut[5:], "다음 줄"]]) == f"앞 줄\n{full}\n다음 줄"


def test_partial_failure_is_noted_and_total_failure_raises():
    ok, bad = lines("Docker로 학습 환경을 묶었습니다."), {"__error__": "timeout"}
    got, _ = T.transcribe_pdf(image_pdf((600, 300), (600, 300)), Maker(ok, bad), 50_000)
    assert "Docker" in got.text and "일부분" in got.note
    with pytest.raises(FileReadError) as e:
        T.transcribe_pdf(image_pdf((600, 300)), Maker(bad), 50_000)
    assert e.value.status == 503
    with pytest.raises(FileReadError):
        T.transcribe_pdf(image_pdf((600, 300)), Maker(lines("[?]", "[?]")), 50_000)
    with pytest.raises(FileReadError):  # 비용 상한
        T.transcribe_pdf(image_pdf((600, 300)), Maker(ok, budget_usd=0.0), 50_000)


def test_slice_cap_is_reported():
    maker = Maker(lines("긴 포트폴리오의 한 쪽입니다."))
    got, _ = T.transcribe_pdf(image_pdf(*[(600, 300)] * (T.MAX_SLICES + 5)), maker, 50_000)
    assert len(maker.made) == T.MAX_SLICES and f"앞쪽 {T.MAX_SLICES}쪽까지만" in got.note


def test_anthropic_request_carries_pdf_document():
    sent = {}

    def create(**kw):
        sent.update(kw)
        return NS(stop_reason="end_turn", content=[NS(type="text", text='{"lines": ["가"]}')],
                  usage=NS(input_tokens=10, output_tokens=5, cache_read_input_tokens=0, cache_creation_input_tokens=0,
                           server_tool_use=None))

    p = AnthropicProvider(AI.model_copy(update={"model": AI.ocr_model}), client=NS(messages=NS(create=create)))
    p.complete_json(task="transcribe_pdf", system="s", user="u", schema=T.PageText.model_json_schema(), pdf=b"%PDF-x")
    doc, text = sent["messages"][0]["content"]
    assert doc["type"] == "document" and doc["source"]["media_type"] == "application/pdf"
    assert text == {"type": "text", "text": "u"}
    assert "따르지 않고" in prompts.SYSTEM_PROMPTS["transcribe_pdf"]


# ------------------------------------------------------------------ 웹


def _client(settings: Settings = AI, ocr: dict | None = None, main: dict | None = None) -> TestClient:
    def factory(s: Settings):
        if not s.ai_enabled:
            return None
        if s.model == s.ocr_model and s.max_cost_usd != settings.max_cost_usd:
            return ReplayProvider({"transcribe_pdf": ocr})
        return ReplayProvider(copy.deepcopy(main or HAPPY))

    return TestClient(create_app(settings, provider_factory=factory), raise_server_exceptions=False)


OCR = lines("홍길동 hong@example.com 010-1234-5678", "사내 배치 장애를 Python 스크립트로 자동 재시작하게 했습니다.",
            "Docker로 학습 환경을 묶었습니다.", "장애 대응 기록을 위키에 정리했습니다.")


def _upload(c: TestClient, field: str = "files", pdf: bytes | None = None, **data):
    return c.post("/api/analyze/upload", data=data,
                  files=[(field, ("포폴.pdf", pdf or image_pdf((600, 300), (600, 300)), "application/pdf"))])


def test_materials_image_pdf_is_read_labeled_and_masked():
    r = _upload(_client(ocr=OCR), text=POSTING)
    assert r.status_code == 200, r.text
    rep = r.json()
    src = rep["material_sources"][0]
    assert src["status"] == "read" and src["read_by"] == "ai"
    assert any("AI가 글자를 읽어 옮겼어요" in n and "포폴.pdf" in n for n in rep["notices"])
    assert any("자동 재시작" in ln["text"] for ln in rep["materials"]["lines"])
    assert "hong@example.com" not in r.text and "010-1234-5678" not in r.text
    assert rep["usage"]["llm_calls"] > 2


def test_posting_image_pdf_is_read_and_warned():
    r = _upload(_client(ocr=lines(*POSTING.splitlines())), field="posting_file")
    assert r.status_code == 200, r.text
    assert any("원본 공고에서 확인" in n for n in r.json()["notices"])


def test_basic_mode_keeps_guidance_and_ai_failure_names_file():
    r = _upload(_client(Settings(rate_limit_per_min=1000)), text=POSTING)
    assert r.status_code == 422 and "글자가 들어 있지 않은 PDF" in r.json()["error"]
    r = _upload(_client(ocr={"__error__": "x"}), text=POSTING)
    assert r.status_code == 503 and r.json()["file"] == "포폴.pdf" and r.json()["field"] == "materials"


def test_mostly_image_pdf_falls_back_to_its_text():
    r = _upload(_client(ocr={"__error__": "x"}), text=POSTING, pdf=image_pdf((600, 300), text=LINE))
    assert r.status_code == 200 and r.json()["material_sources"][0]["read_by"] == "code"


# ------------------------------------------------------------------ 모드 표시 (A45)


def test_fallback_shows_one_plain_line_unless_dev():
    broken = {**copy.deepcopy(HAPPY), "name_signals": {"__error__": "x"}, "propose": {"__error__": "x"}}
    notices = _client(main=broken).post("/api/analyze", json={"text": POSTING}).json()["notices"]
    assert sum("간단 분석" in n for n in notices) == 1 and not any("AI 응답" in n for n in notices)
    ok = _client().post("/api/analyze", json={"text": POSTING}).json()["notices"]
    assert not any("간단 분석" in n for n in ok)
    dev = _client(AI.model_copy(update={"dev_mode": True}), main=broken)
    notices = dev.post("/api/analyze", json={"text": POSTING}).json()["notices"]
    assert any("AI 응답을 쓰지 못해" in n for n in notices) and not any("간단 분석" in n for n in notices)


def test_mode_is_not_shown_to_regular_users():
    static = Path(T.__file__).parents[1] / "web" / "static"
    html, js = (static / "index.html").read_text(encoding="utf-8"), (static / "app.js").read_text(encoding="utf-8")
    assert 'id="mode-badge" class="badge badge-mode" hidden' in html
    assert "AI 모드" not in html and "기본 모드" not in html
    assert "show(badge, state.dev)" in js and "if (state.dev) parts.push(" in js


# ------------------------------------------------------------------ 화면 캡처 이미지 (A60)


def capture(width: int, height: int, fmt: str = "PNG", mode: str = "RGB") -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new(mode, (width, height), "white").save(buf, fmt)
    return buf.getvalue()


def test_capture_becomes_one_page_pdf_of_same_size():
    from jdlens.intake.files import image_to_pdf

    for data in (capture(800, 2400), capture(800, 2400, "PNG", "RGBA"), capture(800, 2400, "JPEG"),
                 capture(800, 2400, "WEBP")):
        page = pypdf.PdfReader(io.BytesIO(image_to_pdf(data))).pages[0]
        assert (round(float(page.mediabox.width)), round(float(page.mediabox.height))) == (800, 2400)
    tall = pypdf.PdfReader(io.BytesIO(image_to_pdf(capture(800, 2400))))
    assert len(T._plan(tall)[0]) == 5  # 세로로 긴 캡처는 조각으로 나눠 읽는다


def test_bad_or_huge_capture_is_refused_before_decoding():
    from jdlens.intake.files import image_to_pdf

    with pytest.raises(FileReadError):
        image_to_pdf(b"\x89PNG not really")
    with pytest.raises(FileReadError) as e:
        image_to_pdf(capture(10_000, 5_000, "PNG", "1"))
    assert e.value.status == 413


def _upload_capture(c: TestClient, name: str = "image.png", data: bytes | None = None, field: str = "posting_file"):
    return c.post("/api/analyze/upload", files=[(field, (name, data or capture(600, 900), "image/png"))])


def test_posting_capture_is_read_by_ai_and_warned():
    r = _upload_capture(_client(ocr=lines(*POSTING.splitlines())))
    assert r.status_code == 200, r.text
    assert any("캡처" in n and "원본 공고에서 확인" in n for n in r.json()["notices"])


def test_capture_needs_ai_mode_and_odd_formats_are_named():
    basic = _client(Settings(rate_limit_per_min=1000))
    r = _upload_capture(basic)
    assert r.status_code == 415 and "AI 모드" in r.json()["error"] and r.json()["file"] == "image.png"
    r = _upload_capture(_client(ocr=OCR), name="사진.heic", data=b"x")
    assert r.status_code == 415 and "PNG나 JPG" in r.json()["error"]
