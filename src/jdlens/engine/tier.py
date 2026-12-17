"""필수/우대 구분 (F13, DECISION A54). 결정적, LLM 없음.

신호의 구분(tier) = 근거 문장 섹션 가운데 무게가 가장 큰 것: required > duties > preferred > intro > etc.
필수 문장이 하나라도 끼면 그 신호는 "빠지면 곤란한 것"이다. 업무는 "입사 후 할 일",
우대는 "있으면 앞서는 것". 신호 강도 점수는 건드리지 않는다: tier는 표시와 순서에만 쓴다.
"""
from __future__ import annotations

from collections.abc import Iterable

from jdlens.models import Posting, Signal, Tier

TIER_ORDER: tuple[Tier, ...] = ("required", "duties", "preferred", "intro", "etc")
_RANK = {t: i for i, t in enumerate(TIER_ORDER)}
# 짧은 이름 (내부·문서용). 화면은 배지 대신 "필수 요건 / 주요 업무 / 우대 사항" 묶음 제목을 쓴다 (A54).
TIER_LABELS: dict[str, str] = {"required": "필수", "duties": "주요 업무", "preferred": "우대"}


def tier_rank(tier: str) -> int:
    """작을수록 무겁다. 모르는 값은 맨 뒤."""
    return _RANK.get(tier, len(TIER_ORDER))


def section_tier(section: str) -> Tier:
    return section if section in _RANK else "etc"  # type: ignore[return-value]


def tier_of_sections(sections: Iterable[str]) -> Tier:
    """섹션들 가운데 가장 무거운 것. 비었으면 etc."""
    best: Tier = "etc"
    for sec in sections:
        t = section_tier(sec)
        if tier_rank(t) < tier_rank(best):
            best = t
    return best


def signal_tier(signal: Signal, posting: Posting) -> Tier:
    sec = {s.sent_id: s.section for s in posting.sentences}
    return tier_of_sections(sec[i] for i in signal.sent_ids if i in sec)


def assign_tiers(signals: list[Signal], posting: Posting | None) -> list[Signal]:
    """신호마다 tier를 근거 문장으로 다시 정한다. 엔진·AI·재검증 어느 경로에서 와도 같은 값이 된다."""
    if posting is None:
        return signals
    return [s.model_copy(update={"tier": signal_tier(s, posting)}) for s in signals]


__all__ = ["TIER_LABELS", "TIER_ORDER", "assign_tiers", "section_tier", "signal_tier",
           "tier_of_sections", "tier_rank"]
