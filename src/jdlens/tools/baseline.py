"""compare_with_baseline, score_signals (F2). LLM을 부르지 않는다."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

from jdlens.models import (
    Baseline,
    BaselineMatch,
    CandidateSentence,
    Posting,
    Sentence,
    SignalCandidate,
    SignalLevel,
    SignalScore,
    ToolError,
)

BASELINE_DIR = Path(__file__).resolve().parent.parent / "data" / "baselines"
STRONG_MIN = 6
MEDIUM_MIN = 3


@lru_cache
def load_baseline(name: str = "ai_infra") -> Baseline:
    raw = yaml.safe_load((BASELINE_DIR / f"{name}.yaml").read_text(encoding="utf-8"))
    return Baseline.model_validate(raw)


def _has_any(text: str, words: list[str]) -> bool:
    lowered = text.lower()
    return any(word.lower() in lowered for word in words)


def _matched_item(text: str, baseline: Baseline) -> str | None:
    for entry in baseline.common_items:
        if _has_any(text, entry.keywords):
            return entry.item
    return None


def _is_distinctive(text: str, baseline: Baseline) -> bool:
    """강조어, 산출물을 만드는 일, 회사 환경·제약 중 하나라도 있으면 공통으로 접지 않는다 (D18)."""
    makes_deliverable = _has_any(text, baseline.deliverable_words) and _has_any(text, baseline.making_words)
    return (
        _has_any(text, baseline.emphasis_words)
        or makes_deliverable
        or _has_any(text, baseline.context_words)
    )


def compare_with_baseline(sentences: list[Sentence], baseline: Baseline) -> list[BaselineMatch]:
    """기준선 키워드가 있고 _is_distinctive가 아니면 공통이다 (DECISION D18)."""
    matches = []
    for sentence in sentences:
        item = _matched_item(sentence.text, baseline)
        distinctive = _is_distinctive(sentence.text, baseline)
        matches.append(
            BaselineMatch(sent_id=sentence.sent_id, common=bool(item) and not distinctive, matched_item=item)
        )
    return matches


def _breakdown(sentences: list[Sentence], baseline: Baseline) -> dict[str, int]:
    """PRD §5.1 조건을 신호 단위로 한 번씩 적용한다 (DECISION D19)."""
    sections = {s.section for s in sentences}
    rules = {
        "강조어": (3, any(_has_any(s.text, baseline.emphasis_words) for s in sentences)),
        "위치": (2, bool(sections & {"intro", "duties"})),
        "산출물": (2, any(_has_any(s.text, baseline.deliverable_words) for s in sentences)),
        "반복": (2, len(sections) >= 2),
        "우대만": (1, sections == {"preferred"}),
    }
    return {name: points for name, (points, hit) in rules.items() if hit}


MUST_COVER_MIN = 4  # 문장 하나로 이 점수 이상이면 신호에 넣거나 빼는 이유를 적어야 한다 (D33)
SIMILAR_MIN = 0.45  # 글자 2-gram 자카드 유사도. 이 이상이면 같은 말로 본다


def _bigrams(text: str) -> set[str]:
    compact = "".join(text.split())
    return {compact[i:i + 2] for i in range(len(compact) - 1)}


def _similarity(a: str, b: str) -> float:
    left, right = _bigrams(a), _bigrams(b)
    return len(left & right) / len(left | right) if left and right else 0.0


def candidate_sentences(posting: Posting, baseline: Baseline, common_ids: set[str]) -> list[CandidateSentence]:
    """공통이 아닌 문장을 문장 하나 기준 점수 순으로 돌려준다 (D33).

    다른 섹션에서 거의 같은 말을 하는 문장은 similar로 묶어 알려 준다 (§5.1 '반복'을 놓치지 않게).
    """
    unique = [s for s in posting.sentences if s.sent_id not in common_ids]
    candidates = []
    for sentence in unique:
        breakdown = _breakdown([sentence], baseline)
        similar = [
            other.sent_id for other in unique
            if other.section != sentence.section and _similarity(sentence.text, other.text) >= SIMILAR_MIN
        ]
        score = sum(breakdown.values()) + (2 if similar else 0)
        reasons = list(breakdown) + (["반복"] if similar else [])
        candidates.append(CandidateSentence(
            sent_id=sentence.sent_id, score=score, reasons=reasons, similar=similar,
            must_cover=score >= MUST_COVER_MIN,
        ))
    return sorted(candidates, key=lambda c: -c.score)


def _level(score: int) -> SignalLevel | None:
    if score >= STRONG_MIN:
        return "strong"
    return "medium" if score >= MEDIUM_MIN else None


def score_signals(
    candidates: list[SignalCandidate], posting: Posting, baseline: Baseline
) -> list[SignalScore] | ToolError:
    by_id = {s.sent_id: s for s in posting.sentences}
    scores = []
    for candidate in candidates:
        unknown = [sid for sid in candidate.sent_ids if sid not in by_id]
        if unknown:
            return ToolError(error=f"{candidate.signal_id}: 공고에 없는 문장 ID {unknown}")
        breakdown = _breakdown([by_id[sid] for sid in candidate.sent_ids], baseline)
        total = sum(breakdown.values())
        scores.append(
            SignalScore(signal_id=candidate.signal_id, score=total, level=_level(total), breakdown=breakdown)
        )
    return scores
