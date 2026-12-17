"""A58: 동향 요약에 기사의 관련 문단만 보내기, 검색 지역, 단계별 추적 로그 (숫자만)."""
from __future__ import annotations

import logging
from datetime import date
from types import SimpleNamespace as NS

from jdlens import trace
from jdlens.ai.enrich import ai_trends
from jdlens.ai.news import FOCUS_CHARS, focus_terms, focus_text
from jdlens.ai.provider import AnthropicProvider, DailySpend, ReplayProvider, ReplayWebTools
from jdlens.config import Settings
from jdlens.models import Signal

TODAY = date(2026, 12, 13)
FILLER = "오늘 날씨와 상관없는 다른 소식을 길게 전합니다. " * 8  # 회사·신호와 관계없는 문단


def _article(company: str = "한빛AI") -> str:
    lines = [f"{company}, 새 서비스 공개", FILLER]
    lines += [FILLER] * 20
    lines.insert(10, f"{company}는 GPU 스케줄러를 사내 표준으로 바꿨다고 밝혔다.")
    lines.insert(18, "Kubernetes 클러스터 운영 자동화를 넓힌다.")
    return "\n".join(lines)


SIGNALS = [
    Signal(signal_id="S1", name="GPU 스케줄러", sent_ids=["duties-1"], score=9, level="strong"),
    Signal(signal_id="S2", name="Kubernetes 운영 자동화", sent_ids=["duties-2"], score=4, level="medium"),
]


# ------------------------------------------------------------------ focus_text

def test_focus_terms_drop_generic_words_and_keep_order():
    assert focus_terms(["GPU 스케줄러 운영 경험", "Kubernetes 운영", "gpu"]) == ["gpu", "스케줄러", "kubernetes"]


def test_focus_keeps_lead_and_relevant_paragraphs_in_order():
    text = _article()
    out = focus_text(text, "(주)한빛AI", focus_terms(s.name for s in SIGNALS))
    lines = out.split("\n")
    assert lines[0] == "한빛AI, 새 서비스 공개"  # 첫 문단은 늘 남는다
    assert "GPU 스케줄러를 사내 표준으로" in out and "Kubernetes 클러스터" in out
    assert out.index("GPU 스케줄러") < out.index("Kubernetes")  # 원래 순서
    assert "…" in lines and FILLER.strip() not in out  # 관계없는 문단은 빠진다
    assert len(out) <= FOCUS_CHARS < len(text)
    for line in lines:  # 보낸 문단은 모두 원문의 일부라 인용 검사(V2)가 원문으로 그대로 된다
        assert line == "…" or line in text


def test_focus_returns_short_text_unchanged():
    assert focus_text("짧은 기사\n둘째 줄", "한빛AI", ["gpu"]) == "짧은 기사\n둘째 줄"


def test_focus_falls_back_to_head_when_nothing_matches():
    text = "\n".join([FILLER] * 30)
    assert focus_text(text, "없는회사", ["없는낱말"]) == text[:FOCUS_CHARS]


def test_focus_is_deterministic():
    text, terms = _article(), focus_terms(s.name for s in SIGNALS)
    assert focus_text(text, "한빛AI", terms) == focus_text(text, "한빛AI", terms)


# ------------------------------------------------------------------ ai_trends

def _web(text: str) -> ReplayWebTools:
    url = "https://www.etnews.com/a/1"
    return ReplayWebTools([{"title": "한빛AI 소식", "url": url, "page_age": "2026-11-20"}],
                          {url: {"text": text, "published_at": "2026-11-20"}})


def _replay() -> ReplayProvider:
    quote = "한빛AI는 GPU 스케줄러를 사내 표준으로 바꿨다고 밝혔다."
    return ReplayProvider({
        "trends_queries": {"queries": ["한빛AI"]},
        "trends_pick": {"urls": ["https://www.etnews.com/a/1"]},
        "trends": {"facts": [{"ref": "F1", "summary": "GPU 스케줄러 표준화", "url": "https://www.etnews.com/a/1",
                              "quote": quote}], "hypotheses": []},
    })


def test_trends_sends_focused_article_and_quote_still_checks(caplog):
    p = _replay()
    with caplog.at_level(logging.INFO, logger="jdlens.trace"):
        r = ai_trends(p, _web(_article()), "한빛AI", SIGNALS, TODAY)
    sent = p.calls[-1]["user"]
    assert "GPU 스케줄러를 사내 표준으로" in sent and FILLER.strip() not in sent
    assert [f.fact_id for f in r.value.facts] == ["T1"] and not r.violations
    lines = [rec.getMessage() for rec in caplog.records]
    inp = next(x for x in lines if "step=trends_input" in x)
    assert "focus=on" in inp and "pages=1" in inp
    chk = next(x for x in lines if "step=trends_check" in x)
    assert "facts=1" in chk and "v2=0" in chk


def test_trends_focus_off_sends_head_of_article():
    p = _replay()
    ai_trends(p, _web(_article()), "한빛AI", SIGNALS, TODAY, focus=False)
    assert FILLER.strip() in p.calls[-1]["user"]


# ------------------------------------------------------------------ trace

def test_trace_keeps_numbers_and_short_names_only():
    line = trace.step("ab12cd34", "trends", model="claude-haiku-5-5", ms=120, usd=0.0012, on=True,
                      text="공고 원문이 여기에 들어오면 안 됩니다", url="https://a.example/x?q=1")
    assert line == "run=ab12cd34 step=trends model=claude-haiku-5-5 ms=120 usd=0.0012 on=on"


def test_settings_reads_trends_focus():
    assert Settings.from_env({}).trends_focus is True
    assert Settings.from_env({"JDLENS_TRENDS_FOCUS": "false"}).trends_focus is False


def test_anthropic_call_leaves_one_trace_line_without_text(caplog):
    resp = NS(stop_reason="end_turn", content=[NS(type="text", text='{"ok": true}')],
              usage=NS(input_tokens=1000, output_tokens=200, cache_read_input_tokens=0,
                       cache_creation_input_tokens=0, server_tool_use=None))
    client = NS(messages=NS(create=lambda **kw: resp))
    p = AnthropicProvider(Settings(anthropic_api_key="sk-test-not-real"), client=client, daily=DailySpend())
    secret = "내 자료 비밀 문장"
    with caplog.at_level(logging.INFO, logger="jdlens.trace"):
        p.complete_json(task="trends", system="s", user=secret, schema={"type": "object", "properties": {}})
    (line,) = [rec.getMessage() for rec in caplog.records]
    assert f"run={p.run_id} step=trends model=claude-sonnet-5-5" in line
    assert "input=1000 output=200" in line and "usd=0.004" in line
    assert secret not in line
