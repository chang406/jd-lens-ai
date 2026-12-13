"""verify_report, V1~V7 (F7). LLM을 쓰지 않는 순수 함수다.

원문(공고·페이지·내 자료)은 VerifyContext로 받는다 (DECISION D20).
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import TypeVar

from pydantic import BaseModel

from jdlens.models import (
    Diagnosis,
    Fact,
    Proposal,
    Report,
    Rewrite,
    RuleId,
    Signal,
    StageAResult,
    StageBResult,
    VerifyContext,
    VerifyOutcome,
    VerifyResult,
)

MIN_QUOTE_CHARS = 10
MIN_LINE_QUOTE_CHARS = 5
MIN_DONE_CRITERIA = 2
RECENT_MONTHS = 6  # '최근'의 기준 (DECISION D28)
STALE_AFTER = timedelta(days=183)  # 6개월이 지나면 '지난 소식'
MAX_FACT_AGE = timedelta(days=365)  # 12개월이 지나면 리포트에 넣지 않는다

_BLANK = re.compile(r"\[채워 넣기:[^\]]*\]")
_ENGLISH = re.compile(r"[A-Za-z][A-Za-z0-9+#./-]*")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")

T = TypeVar("T", bound=BaseModel)


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def quote_in(quote: str, source: str, min_chars: int = MIN_QUOTE_CHARS) -> bool:
    """공백·줄바꿈만 정리하고 부분 문자열로 비교한다 (DECISION D14)."""
    cleaned = normalize(quote)
    return len(cleaned) >= min_chars and cleaned in normalize(source)


def normalize_url(url: str) -> str:
    return url.split("#")[0].rstrip("/")


def diagnosis_id(signal_id: str) -> str:
    return f"D:{signal_id}"


def _result(item_id: str, rule: RuleId, reason: str | None) -> VerifyResult:
    return VerifyResult(item_id=item_id, rule=rule, status="fail" if reason else "pass", reason=reason or "")


# ---------- 단계 A ----------

def check_v1(signal: Signal, ctx: VerifyContext) -> VerifyResult:
    ok = quote_in(signal.quote, ctx.posting_text)
    return _result(signal.signal_id, "V1", None if ok else "인용이 공고 본문에 없거나 10자보다 짧습니다")


def _page_for(fact: Fact, ctx: VerifyContext):
    pages = {normalize_url(url): page for url, page in ctx.pages.items()}
    return pages.get(normalize_url(fact.url))


def check_v2(fact: Fact, ctx: VerifyContext) -> VerifyResult:
    page = _page_for(fact, ctx)
    if page is None:
        return _result(fact.fact_id, "V2", "fetch_page로 연 적이 없는 URL입니다")
    ok = quote_in(fact.quote, page.text)
    return _result(fact.fact_id, "V2", None if ok else "인용이 페이지 본문에 없거나 10자보다 짧습니다")


def check_v3(fact: Fact, ctx: VerifyContext) -> VerifyResult:
    """날짜는 fetch_page가 찾은 값만 인정한다 (DECISION D21). 오래된 것은 실패가 아니다."""
    page = _page_for(fact, ctx)
    if fact.published_at is None:
        return _result(fact.fact_id, "V3", "날짜가 없습니다")
    if page is None or page.published_at != fact.published_at:
        return _result(fact.fact_id, "V3", "날짜가 fetch_page가 찾은 게시일과 다릅니다")
    return _result(fact.fact_id, "V3", None)


def check_v4(signal: Signal, ctx: VerifyContext) -> VerifyResult:
    """묶은 문장이 전부 공통이면 고유 신호가 아니다 (DECISION D18)."""
    disguised = set(signal.sent_ids) <= ctx.common_sent_ids
    return _result(signal.signal_id, "V4", "기준선과 같은 공통 요구입니다" if disguised else None)


def verify_stage_a(result: StageAResult, ctx: VerifyContext) -> VerifyOutcome:
    results: list[VerifyResult] = []
    for signal in result.signals:
        results += [check_v1(signal, ctx), check_v4(signal, ctx)]
    for fact in result.facts:
        results += [check_v2(fact, ctx), check_v3(fact, ctx)]
    return _outcome(results)


# ---------- 단계 B ----------

def check_v5(diagnosis: Diagnosis, ctx: VerifyContext) -> VerifyResult:
    item_id = diagnosis_id(diagnosis.signal_id)
    if diagnosis.verdict == "missing":
        return _result(item_id, "V5", None)
    if not diagnosis.evidence:
        return _result(item_id, "V5", "근거 줄 번호가 없습니다")
    lines = {line.line_id: line.text for line in ctx.materials}
    for evidence in diagnosis.evidence:
        if evidence.line_id not in lines:
            return _result(item_id, "V5", f"{evidence.line_id}번 줄이 자료에 없습니다")
        if not quote_in(evidence.quote, lines[evidence.line_id], MIN_LINE_QUOTE_CHARS):
            return _result(item_id, "V5", f"{evidence.line_id}번 줄의 내용과 인용이 다릅니다")
    return _result(item_id, "V5", None)


def invented_tokens(after: str, original: str) -> list[str]:
    """빈칸 밖에서, 원래 줄에 없는 영문 토큰과 숫자를 찾는다 (DECISION D17)."""
    body = _BLANK.sub(" ", after)
    source = original.lower()
    words = [w.rstrip("./-") for w in _ENGLISH.findall(body)]
    invented = [w for w in words if len(w) >= 2 and w.lower() not in source]
    known_numbers = set(_NUMBER.findall(original))
    invented += [n for n in _NUMBER.findall(_ENGLISH.sub(" ", body)) if n not in known_numbers]
    return invented


def check_v6(rewrite: Rewrite, ctx: VerifyContext) -> VerifyResult:
    lines = {line.line_id: line.text for line in ctx.materials}
    original = lines.get(rewrite.line_id)
    if original is None:
        return _result(rewrite.rewrite_id, "V6", f"{rewrite.line_id}번 줄이 자료에 없습니다")
    if normalize(rewrite.before) not in normalize(original):
        return _result(rewrite.rewrite_id, "V6", "Before가 원래 줄과 다릅니다")
    invented = invented_tokens(rewrite.after, original)
    reason = f"원래 줄에 없는 내용: {', '.join(invented)}" if invented else None
    return _result(rewrite.rewrite_id, "V6", reason)


def check_v7(
    proposal: Proposal, signals: list[Signal], ctx: VerifyContext, fact_ids: set[str] | None = None
) -> VerifyResult:
    levels = {s.signal_id: s.level for s in signals}
    reason = None
    if not proposal.signal_ids or any(sid not in levels for sid in proposal.signal_ids):
        reason = "존재하지 않는 신호를 참조합니다"
    elif fact_ids is not None and any(fid not in fact_ids for fid in proposal.fact_ids):
        reason = "존재하지 않는 동향을 참조합니다"
    elif not any(levels[sid] == "strong" for sid in proposal.signal_ids):
        reason = "강한 신호와 연결되지 않았습니다"
    elif len(proposal.done_criteria) < MIN_DONE_CRITERIA:
        reason = "완료 기준이 2개보다 적습니다"
    elif proposal.weeks > ctx.prep_weeks:
        reason = f"기간({proposal.weeks}주)이 준비 기간({ctx.prep_weeks}주)보다 깁니다"
    elif len(proposal.weekly_plan) != proposal.weeks:
        reason = f"주차별 계획이 {len(proposal.weekly_plan)}개입니다 (기간 {proposal.weeks}주와 같아야 합니다)"
    return _result(proposal.proposal_id, "V7", reason)


def verify_stage_b(
    result: StageBResult, signals: list[Signal], ctx: VerifyContext, fact_ids: set[str] | None = None
) -> VerifyOutcome:
    results = [check_v5(d, ctx) for d in result.diagnoses]
    results += [check_v6(r, ctx) for r in result.rewrites]
    results += [check_v7(p, signals, ctx, fact_ids) for p in result.proposals]
    return _outcome(results)


# ---------- 전체 ----------

def _outcome(results: list[VerifyResult]) -> VerifyOutcome:
    return VerifyOutcome(passed=all(r.status == "pass" for r in results), results=results)


def verify_report(report: Report, ctx: VerifyContext) -> VerifyOutcome:
    stage_a = verify_stage_a(report, ctx)
    stage_b = verify_stage_b(report, report.signals, ctx, {f.fact_id for f in report.facts})
    return _outcome(stage_a.results + stage_b.results)


def too_old(fact: Fact, today: date) -> bool:
    """12개월보다 오래된 동향. 리포트에 넣지 않는다 (DECISION D28)."""
    return bool(fact.published_at and today - fact.published_at > MAX_FACT_AGE)


def mark_stale(facts: list[Fact], today: date) -> list[Fact]:
    """6개월보다 오래된 동향에 '지난 소식' 표시를 한다 (V3, DECISION D28)."""
    return [
        f.model_copy(update={"stale": bool(f.published_at and today - f.published_at > STALE_AFTER)})
        for f in facts
    ]


_ID_OF = {
    "signals": lambda s: s.signal_id,
    "facts": lambda f: f.fact_id,
    "diagnoses": lambda d: diagnosis_id(d.signal_id),
    "rewrites": lambda r: r.rewrite_id,
    "proposals": lambda p: p.proposal_id,
}


def drop_failed(result: T, outcome: VerifyOutcome) -> tuple[T, int]:
    """검증에 실패한 항목과, 그 항목에 기댄 가설을 뺀다. (결과, 제외 건수)를 돌려준다."""
    failed = {r.item_id for r in outcome.results if r.status == "fail"}
    update: dict[str, list] = {}
    for field, id_of in _ID_OF.items():
        if hasattr(result, field):
            update[field] = [item for item in getattr(result, field) if id_of(item) not in failed]
    if hasattr(result, "hypotheses"):
        update["hypotheses"] = [h for h in result.hypotheses if not failed & set(h.based_on)]
    removed = sum(len(getattr(result, field)) - len(kept) for field, kept in update.items())
    return result.model_copy(update=update), removed
