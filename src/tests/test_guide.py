"""신호의 의미·할 일 고정 규칙 (DECISION A23)."""
from __future__ import annotations

from jdlens.engine.guide import fill_guides
from jdlens.models import Signal


def _sig(sid: str, name: str, **kw) -> Signal:
    return Signal(signal_id=sid, name=name, sent_ids=["P1"], score=4, level="strong", **kw)


def test_fills_by_theme_and_no_repeat() -> None:
    out = fill_guides([_sig("S1", "고객 문제 정의"), _sig("S2", "고객 경험 개선"), _sig("S3", "알 수 없는 것")], None)
    assert all(s.meaning and s.action for s in out)
    assert "고객" in out[0].meaning
    assert out[1].meaning != out[0].meaning  # 같은 주제는 한 번만
    assert "흔한 공고" in out[2].meaning  # 주제를 못 고르면 기본 문장


def test_keeps_ai_text() -> None:
    s = _sig("S1", "데이터 기반 결정", meaning="AI 뜻", action="AI 할 일")
    out = fill_guides([s], None)
    assert (out[0].meaning, out[0].action) == ("AI 뜻", "AI 할 일")
