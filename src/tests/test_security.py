"""보안 검토 회귀 테스트: 정규식 되돌아가기(H1·L2), PDF 폭탄(H2), 속도 제한 우회(M2), 내부 사유 노출(L1).

DNS 리바인딩(H3)은 test_fetch.py, Markdown 이스케이프(L5)는 test_report_md.py에 있다.
"""
from __future__ import annotations

import random
import re
import time
import zlib
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from jdlens.config import Settings
from jdlens.engine import classify as cl
from jdlens.engine.materials import EMAIL_MASK, load_materials, mask_text
from jdlens.intake.fetch import FetchResult
from jdlens.intake.posting import MAX_SENTENCE_CHARS, parse_posting
from jdlens.intake.files import PDF_MAX_PAGES, FileReadError, read_pdf
from jdlens.web import app as web_app
from jdlens.web.app import create_app
from jdlens.web.ratelimit import SlidingWindowLimiter, client_key

N = 50_000
MIXED = ("1.,;:!?-()[]{}<>@#%&*/\\|~`'\"가a " * 2000)[:N]
ADVERSARIAL = {
    "digits": "1" * N,
    "latin": "a" * N,
    "hangul": "가" * N,
    "mixed": MIXED,
    "dotted": "1." * (N // 2),
    "digits_space": "1" + " " * (N - 1),
    "punct_then_word": "." * (N - 1) + "가",
}


# ---------------------------------------------------------------- H1 정규식·문장 길이


def test_metric_years_punct_regexes_are_linear():
    t0 = time.perf_counter()
    for s in ADVERSARIAL.values():
        list(cl._METRIC.finditer(s))
        cl._YEARS.search(s)
        cl._PUNCT_END.sub("", s)
    assert time.perf_counter() - t0 < 1.0  # 고치기 전: "1"*50000 하나에 수 분


def test_bounded_regexes_give_same_results_as_before():
    """상한·시작 위치 제한이 판정 근거를 바꾸지 않는다 (예전 정규식과 무작위 비교)."""
    units = (r"(%|퍼센트|percent|배|x(?![a-z])|ms|밀리초|초 이내|초|분 이내|tb|pb|gb|대|노드|nodes?|장|만\s*건|만|억|천|"
             r"rps|qps|tps|req/s|times|gpus?)")
    old_metric = re.compile(r"(\d+(?:[.,]\d+)*)\s*" + units, re.IGNORECASE)
    old_years = re.compile(r"\d+\s*\+?\s*(년|years?|yrs?)", re.IGNORECASE)
    old_punct = re.compile(r"[\s.!?。…·:;,)\]]+$")
    alphabet = list("0123456789.., +  %x배대년만건 years가a-v!?)]")
    rnd = random.Random(7)
    for _ in range(20_000):
        s = "".join(rnd.choice(alphabet) for _ in range(rnd.randint(1, 30)))
        assert [(m.span(), m.groups()) for m in old_metric.finditer(s)] == \
               [(m.span(), m.groups()) for m in cl._METRIC.finditer(s)], s
        a, b = old_years.search(s), cl._YEARS.search(s)
        assert (a and a.span()) == (b and b.span()), s
        assert old_punct.sub("", s) == cl._PUNCT_END.sub("", s), s


def test_long_lines_are_chunked_without_losing_text():
    words = " ".join(f"단어{i}" for i in range(2000))  # 공백 있는 긴 줄
    for line in (words, "가" * 5000):
        p = parse_posting("자격요건\n" + line)
        assert len(p.sentences) > 1
        assert all(len(s.text) <= MAX_SENTENCE_CHARS for s in p.sentences)
        assert "".join(s.text for s in p.sentences).replace(" ", "") == line.replace(" ", "")
    # 공백에서 자른다 (낱말을 쪼개지 않는다)
    p = parse_posting("자격요건\n" + words)
    assert all(re.fullmatch(r"단어\d+( 단어\d+)*", s.text) for s in p.sentences)
    # 짧은 줄은 그대로
    assert [s.text for s in parse_posting("자격요건\n- 파이썬 경험").sentences] == ["파이썬 경험"]


def test_parse_classify_and_materials_fast_on_adversarial_input():
    from jdlens.engine.baseline import load_baseline

    b = load_baseline()
    t0 = time.perf_counter()
    for s in ADVERSARIAL.values():
        p = parse_posting("자격요건\n" + s)
        for sent in p.sentences:
            cl._metrics(sent.text)
            cl._PUNCT_END.sub("", sent.text)
        load_materials(s)
    assert time.perf_counter() - t0 < 2.0
    cl.classify(parse_posting("자격요건\n" + "1." * (N // 2)), b)  # 고치기 전 ~50초


def test_full_analyze_on_adversarial_input_is_bounded():
    """전체 분석(분류·신호·진단)도 끝난다. 고치기 전에는 "1"*50000 하나가 수 분 걸렸다.

    남은 시간(입력당 1~3초)은 신호 묶기(문장 쌍 비교)와 기준선 YAML의 연차 패턴에서 나온다 — 이 변경 범위 밖.
    """
    from jdlens.pipeline import analyze_text

    t0 = time.perf_counter()
    for k in ("digits", "latin", "hangul", "mixed"):
        analyze_text("자격요건\n" + ADVERSARIAL[k], materials_text=ADVERSARIAL[k])
    assert time.perf_counter() - t0 < 20.0


# ---------------------------------------------------------------- L2 이메일 정규식


def test_email_regex_bounded_and_still_masks():
    t0 = time.perf_counter()
    for s in ("a" * N, "a." * (N // 2), "a@" + "a-" * (N // 2), "a@a" + ".a-" * (N // 3)):
        mask_text(s)
    assert time.perf_counter() - t0 < 1.0  # 고치기 전: "a"*50000 약 2초
    masked, n = mask_text("연락: hong.gil-dong+cv@mail.example.co.kr 입니다")
    assert n == 1 and masked == f"연락: {EMAIL_MASK} 입니다"


# ---------------------------------------------------------------- H2 PDF 폭탄


def _pdf(npages: int, content: bytes) -> bytes:
    stream = zlib.compress(content, 9)
    objs = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        4: b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(stream) + stream + b"\nendstream",
    }
    kids = []
    for i in range(npages):
        kids.append(b"%d 0 R" % (5 + i))
        objs[5 + i] = (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                       b"/Resources << /Font << /F1 3 0 R >> >> /Contents 4 0 R >>")
    objs[2] = b"<< /Type /Pages /Kids [" + b" ".join(kids) + b"] /Count %d >>" % npages
    out, offs = bytearray(b"%PDF-1.4\n"), {}
    for k in sorted(objs):
        offs[k] = len(out)
        out += b"%d 0 obj\n" % k + objs[k] + b"\nendobj\n"
    xref, m = len(out), max(objs)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (m + 1)
    for k in range(1, m + 1):
        out += b"%010d 00000 n \n" % offs[k]
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (m + 1, xref)
    return bytes(out)


LINE = b"BT /F1 12 Tf 72 712 Td (Python batch automation) Tj ET\n"


def _upload(pdf: bytes):
    c = TestClient(create_app(Settings(rate_limit_per_min=1000)), raise_server_exceptions=False)
    return c.post("/api/analyze/upload", data={"text": "자격요건\n파이썬 3년 이상"},
                  files=[("files", ("cv.pdf", pdf, "application/pdf"))])


def test_pdf_normal_still_works():
    pytest.importorskip("pypdf")
    assert "Python batch automation" in read_pdf(_pdf(2, LINE), 50_000).text
    assert _upload(_pdf(2, LINE)).status_code == 200


def test_pdf_too_many_pages_read_up_to_cap():
    """긴 포트폴리오는 거절하지 않고 앞쪽만 읽고 알린다. 읽는 양은 쪽 수 상한으로 묶인다 (A41)."""
    pytest.importorskip("pypdf")
    t0 = time.perf_counter()
    r = _upload(_pdf(PDF_MAX_PAGES + 40, LINE))
    assert r.status_code == 200
    src = r.json()["material_sources"][0]
    assert src["status"] == "read" and f"앞쪽 {PDF_MAX_PAGES}쪽까지만" in src["reason"]
    assert read_pdf(_pdf(PDF_MAX_PAGES + 40, LINE), 50_000).text.count("Python") == PDF_MAX_PAGES
    assert time.perf_counter() - t0 < 3.0


def test_pdf_decompression_bomb_rejected_fast():
    """37KB 파일이 10MB 내용 스트림으로 풀린다 (고치기 전: 글자 추출에 약 50초)."""
    pytest.importorskip("pypdf")
    bomb = _pdf(1, LINE * 150_000)
    assert len(bomb) < 100_000
    t0 = time.perf_counter()
    r = _upload(bomb)
    assert r.status_code == 413
    assert time.perf_counter() - t0 < 3.0


def test_pdf_time_budget_and_char_cap():
    pytest.importorskip("pypdf")
    ticks = iter(range(100))  # 쪽마다 2초씩 흐르는 시계 → 5초 예산에서 멈추고 읽은 데까지 쓴다
    got = read_pdf(_pdf(10, LINE), 50_000, clock=lambda: 2.0 * next(ticks))
    assert got.text.count("Python") == 2 and "10쪽 중 앞쪽 2쪽" in got.note
    slow = iter([0.0, 9.0, 9.0])  # 한 쪽도 못 읽고 시간이 다 되면 거절
    with pytest.raises(FileReadError) as e:
        read_pdf(_pdf(10, LINE), 50_000, clock=lambda: next(slow))
    assert e.value.status == 413 and "시간" in e.value.message
    # 글자 상한을 넘으면 더 읽지 않는다
    one = read_pdf(_pdf(1, LINE * 10), 50_000).text
    got = read_pdf(_pdf(20, LINE * 10), 500)
    assert 500 < len(got.text) < 2 * len(one) + 500 and got.note


# ---------------------------------------------------------------- 문장 수·길이 상한 (웹)


def test_web_rejects_too_many_sentences_and_long_chat_sentences():
    c = TestClient(create_app(Settings(rate_limit_per_min=1000)), raise_server_exceptions=False)
    text = "자격요건\n" + "\n".join(f"- 항목 {i} 경험" for i in range(web_app.MAX_SENTENCES + 1))
    r = c.post("/api/analyze", json={"text": text})
    assert r.status_code == 413
    posting = {"sentences": [{"sent_id": "required-1", "section": "required", "text": "1" * 20_000}]}
    r = c.post("/api/chat", json={"posting": posting, "question": "연차?"})
    assert r.status_code == 413


# ---------------------------------------------------------------- M2 속도 제한 우회


def test_ipv6_keyed_by_slash64():
    assert client_key("2001:db8:1:2:aaaa::1", None, False) == client_key("2001:db8:1:2:ffff::9", None, False)
    assert client_key("2001:db8:1:2::1", None, False) != client_key("2001:db8:1:3::1", None, False)
    assert client_key("2001:db8:1:2::1", None, False) == "2001:db8:1:2::/64"
    assert client_key("::ffff:10.0.0.1", None, False) == "10.0.0.1"
    assert client_key("10.0.0.1", None, False) == "10.0.0.1"
    assert client_key("10.0.0.1", "1.1.1.1, 2001:db8::5", True) == "2001:db8::/64"


def test_key_rotation_cannot_evict_throttled_key():
    now = [0.0]
    lim = SlidingWindowLimiter(2, 60.0, max_keys=3, clock=lambda: now[0])
    assert lim.hit("victim")[0] and lim.hit("victim")[0]
    assert not lim.hit("victim")[0]
    for i in range(1000):  # 새 키를 마구 만들어도
        lim.hit(f"rot-{i}")
    assert not lim.hit("victim")[0]  # 제한이 풀리지 않는다
    assert len(lim._hits) <= 3
    # 표가 활성 키로 가득 차면 새 키들은 공용 버킷 하나를 나눠 쓴다 → 합쳐서 limit까지만
    ok = [lim.hit(f"new-{i}")[0] for i in range(10)]
    assert sum(ok) == 0  # 이미 rot-* 가 공용 버킷을 다 썼다
    # 창이 지나면 쉬는 키는 버려지고 새 키가 다시 들어온다
    now[0] = 61.0
    assert lim.hit("fresh")[0] and "fresh" in lim._hits


def test_rotation_through_web_gets_429():
    c = TestClient(create_app(Settings(rate_limit_per_min=2)), raise_server_exceptions=False)
    codes = [c.post("/api/analyze", json={"text": "자격요건\n- 파이썬 경험"}).status_code for _ in range(3)]
    assert codes[-1] == 429


# ---------------------------------------------------------------- L1 내부 사유 비노출


def test_fetch_failure_reason_is_generic(caplog):
    def blocked(url: str) -> FetchResult:
        return FetchResult(url=url, fetched_at=datetime.now(timezone.utc), error="차단된 주소: 127.0.0.1")

    c = TestClient(create_app(Settings(rate_limit_per_min=1000), fetcher=blocked), raise_server_exceptions=False)
    with caplog.at_level("INFO", logger="jdlens.web"):
        r = c.post("/api/analyze", json={"url": "http://localhost:22/secret"})
    assert r.status_code == 422
    body = r.json()
    assert "127.0.0.1" not in r.text and "차단" not in r.text
    assert body["reason"] == "이 주소는 가져올 수 없어요. 공고 텍스트를 붙여넣어 주세요."
    logs = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "fetch failed: 차단된 주소" in logs
    assert "127.0.0.1" not in logs and "localhost" not in logs
