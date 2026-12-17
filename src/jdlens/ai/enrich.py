"""AI 보강 단계 (PRD F3~F8, §6 V1~V7, DECISION A2·A3).

각 함수는 엔진 결과와 공급자를 받아 **보강된 결과 또는 엔진 결과**를 `Enriched`로 돌려준다.
- LLM 출력은 여기서 정의한 *Draft 모델로 검증한다. Draft에는 공고·내 자료 인용 필드가 없다.
- 그다음 포인터(문장 ID, 줄 번호, 신호 ID, 사실 ID)를 코드로 검사한다.
- 검사에 걸린 항목은 빼고 `violations`에 남긴다 (화면의 "제외 n건").
- 예산 초과·공급자 오류·형식 오류는 `notices`에 안내를 남기고 엔진 결과로 돌아간다.
- AI 자유 글(신호 이름, 진단 note, 제안 title·one_liner·why, 대화 답)에 들어간 따옴표 인용(8자 이상)은
  공고(진단은 내 자료도) 원문에 실제로 있는지 대조한다. 없으면 그 인용을 지우고 포인터(문장 ID·줄 번호·신호 ID)로
  바꾸며 위반(V1/V5)으로 남긴다 (DECISION A2: 화면의 인용 글자는 코드가 원문에서 꺼낸 것만).
- 어떤 경우에도 호출자에게 예외를 던지지 않는다.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from jdlens.ai import prompts
from jdlens import trace
from jdlens.ai.news import NEWS_SITES, NewsCache, focus_terms, focus_text, is_about, recent_results, usable
from jdlens.ai.provider import BudgetExceeded, LLMProvider, WebTools, _to_date
from jdlens.engine.materials import is_label_line
from jdlens.engine.propose import PROPOSAL_COUNT
from jdlens.intake.capture import Bounds, CaptureLine, LineRange, check_bounds, tidy_bounds
from jdlens.verify import P_HYP, invented_tokens, months_before, normalize_ws
from jdlens.models import (
    MIN_EXTENSION_CRITERIA,
    MIN_MINIMUM_CRITERIA,
    SECTION_LABELS,
    ChatAnswer,
    Diagnosis,
    Fact,
    Hypothesis,
    Materials,
    Posting,
    Proposal,
    Rewrite,
    SentenceJudgement,
    Signal,
    Violation,
)

T = TypeVar("T")

ScoreFn = Callable[[list[str]], tuple[int, dict[str, int]]]

STRONG_MIN = 6  # PRD §5.1: 6점 이상 강함
MEDIUM_MIN = 3  # 3~5 보통, 2 이하 제외


@dataclass
class Enriched(Generic[T]):
    """AI 보강 결과. used_ai=False면 value는 엔진 결과(또는 AI 전용 단계면 빈 결과)다."""

    value: T
    used_ai: bool = False
    violations: list[Violation] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)


@dataclass
class Trends:
    facts: list[Fact] = field(default_factory=list)
    hypotheses: list[Hypothesis] = field(default_factory=list)


# ================================================================ Draft 모델 (LLM 출력 계약)


class _Draft(BaseModel):
    model_config = ConfigDict(extra="ignore")


class SignalDraft(_Draft):
    name: str = Field(min_length=1, max_length=40, description="짧은 한국어 신호 이름")
    sent_ids: list[str] = Field(min_length=1, description="공고 문장 ID")
    meaning: str = Field(default="", max_length=120, description="이 회사가 실제로 찾는 사람 (한 문장)")
    action: str = Field(default="", max_length=160, description="지원자가 이력서·면접에서 할 일 (한 문장)")


class SignalsDraft(_Draft):
    signals: list[SignalDraft] = Field(min_length=1)


class LineRangeDraft(_Draft):
    start: int = Field(description="첫 줄 번호 (포함)")
    end: int = Field(description="끝 줄 번호 (포함)")


class TrimDraft(_Draft):
    body: list[LineRangeDraft] = Field(min_length=1, description="공고 본문 줄 범위")
    highlights: list[LineRangeDraft] = Field(default_factory=list, description="회사 실적 줄 범위")
    tags: list[LineRangeDraft] = Field(default_factory=list, description="이 회사·공고의 태그 줄 범위")
    title_line: int | None = Field(default=None, description="공고 제목 줄 번호")
    company_line: int | None = Field(default=None, description="회사 이름 줄 번호")


class DiagnosisDraft(_Draft):
    signal_id: str
    verdict: Literal["proven", "partial", "missing"]
    line_ids: list[int] = Field(default_factory=list, description="근거 줄 번호")
    note: str = Field(default="", max_length=300, description="왜 그렇게 봤는지 결론 한 문장")
    focus: str = Field(default="", description="note에서 가장 중요한 구절 하나를 note에 쓴 그대로")
    gap: str = Field(default="", max_length=300, description="보강할 점 한 문장. 없으면 빈칸")


class DiagnosesDraft(_Draft):
    diagnoses: list[DiagnosisDraft]


class ProposalDraft(_Draft):
    kind: Literal["new", "reinforce"]
    title: str = Field(min_length=1, max_length=80)
    one_liner: str = Field(min_length=1, max_length=200)
    why: str = Field(min_length=1, max_length=500)
    signal_ids: list[str] = Field(min_length=1)
    fact_ids: list[str] = Field(default_factory=list)
    deliverables: list[str] = Field(min_length=1)
    minimum: list[str]
    extension: list[str]


class ProposalsDraft(_Draft):
    proposals: list[dict[str, Any]] = Field(description="ProposalDraft 객체 목록")


class RewriteDraft(_Draft):
    line_id: int
    after: str = Field(min_length=1, max_length=400)
    signal_ids: list[str] = Field(default_factory=list)


class RewritesDraft(_Draft):
    rewrites: list[RewriteDraft]


class ChatDraft(_Draft):
    answer: str = Field(min_length=1, max_length=800)
    sent_ids: list[str] = Field(default_factory=list)
    found: bool


class QueriesDraft(_Draft):
    queries: list[str] = Field(min_length=1)


class PickDraft(_Draft):
    urls: list[str]


class FactDraft(_Draft):
    ref: str | None = None
    url: str
    summary: str = Field(min_length=1, max_length=300)
    quote: str = Field(description="외부 페이지 본문 원문 인용 (V2가 대조)")
    published_at: str | None = Field(default=None, description="참고용. 코드는 페이지에서 읽은 날짜를 쓴다")


class HypothesisDraft(_Draft):
    text: str = Field(min_length=1, max_length=300)
    based_on: list[str] = Field(default_factory=list)


class TrendsDraft(_Draft):
    facts: list[FactDraft] = Field(default_factory=list)
    hypotheses: list[HypothesisDraft] = Field(default_factory=list)


def _inline_refs(schema: dict) -> dict:
    """pydantic JSON schema의 $ref/$defs를 펼친다 (도구 input_schema를 단순하게)."""
    defs = schema.get("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                name = node["$ref"].split("/")[-1]
                return walk(defs[name])
            return {k: walk(v) for k, v in node.items() if k != "$defs"}
        if isinstance(node, list):
            return [walk(x) for x in node]
        return node

    return walk(schema)


def schema_of(model: type[BaseModel]) -> dict:
    s = _inline_refs(model.model_json_schema())
    if model is ProposalsDraft:  # 항목은 개별 검증하지만, 모델에게는 항목 스키마를 보여 준다
        s["properties"]["proposals"]["items"] = _inline_refs(ProposalDraft.model_json_schema())
    return s


# ================================================================ 공통 호출·폴백

BUDGET_NOTICE = "비용 상한에 닿아 {step} AI 단계를 건너뛰고 기본 결과를 썼습니다."
ERROR_NOTICE = "{step}: AI 응답을 쓰지 못해 기본 결과를 썼습니다 ({reason})."
STEP_LABELS = {
    "trim_posting": "공고 본문 고르기",
    "name_signals": "신호 이름 붙이기",
    "diagnose": "내 자료 진단",
    "propose": "포트폴리오 제안",
    "rewrite": "이력서 고쳐 쓰기",
    "chat": "공고와 대화",
    "trends": "회사 동향",
    "company": "회사 알아보기",
}

D = TypeVar("D", bound=BaseModel)


class _Fallback(Exception):
    def __init__(self, notice: str) -> None:
        super().__init__(notice)
        self.notice = notice


def _call(
    provider: LLMProvider,
    task: str,
    step: str,
    user: str,
    draft: type[D],
    *,
    max_tokens: int = 2000,
) -> D:
    label = STEP_LABELS.get(step, step)
    try:
        raw = provider.complete_json(
            task=task,
            system=prompts.SYSTEM_PROMPTS[task],
            user=user,
            schema=schema_of(draft),
            max_tokens=max_tokens,
        )
    except BudgetExceeded:
        raise _Fallback(BUDGET_NOTICE.format(step=label)) from None
    except Exception as e:  # noqa: BLE001 — 공급자 오류는 모두 폴백
        raise _Fallback(ERROR_NOTICE.format(step=label, reason=type(e).__name__)) from None
    try:
        return draft.model_validate(raw)
    except ValidationError:
        raise _Fallback(ERROR_NOTICE.format(step=label, reason="응답 형식 오류")) from None


def _posting_block(posting: Posting, judgements: Sequence[SentenceJudgement] | None = None) -> str:
    cls = {j.sent_id: j.cls for j in judgements or []}
    lines = []
    for s in posting.sentences:
        tag = f" ({cls[s.sent_id]})" if s.sent_id in cls else ""
        lines.append(f"[{s.sent_id}] <{SECTION_LABELS.get(s.section, s.section)}>{tag} {s.text}")
    return "\n".join(lines)


def _signals_block(signals: Sequence[Signal], posting: Posting | None = None) -> str:
    out = []
    for sg in signals:
        out.append(f"{sg.signal_id} ({sg.level}) {sg.name} — 근거 문장: {', '.join(sg.sent_ids)}")
        if posting is not None:
            for sid in sg.sent_ids:
                t = posting.text_of(sid)
                if t:
                    out.append(f"    [{sid}] {t}")
    return "\n".join(out)


def _materials_block(materials: Materials) -> str:
    return "\n".join(f"{ln.line_id}: {ln.text}" for ln in materials.lines)


def _dedupe(seq: Sequence[T]) -> list[T]:
    seen: set = set()
    out: list[T] = []
    for x in seq:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


def _result_line(url: str, r: dict) -> str:
    """검색 결과 한 줄: URL | 제목 | 날짜(page_age) | 요약(snippet). 없는 칸은 비운다."""
    return f"- {url} | {r.get('title', '')} | {r.get('page_age', '') or ''} | {r.get('snippet', '') or ''}"


# ---------------------------------------------------------------- 날조 인용 검사 (A2 보강)

MIN_CHECKED_QUOTE_CHARS = 8
_QUOTE_RE = re.compile(
    r"“([^”\n]{1,400})”|\"([^\"\n]{1,400})\"|‘([^’\n]{1,400})’|'([^'\n]{1,400})'"
    r"|«([^»\n]{1,400})»|「([^」\n]{1,400})」|『([^』\n]{1,400})』"
)


def _scrub_quotes(text: str, sources: Sequence[str], pointer: str) -> tuple[str, list[str]]:
    """따옴표 안 글(공백 정규화 후 8자 이상)이 sources 어디에도 없으면 따옴표째 지우고 pointer로 바꾼다.

    돌려주는 값: (고친 글, 원문에 없던 인용 목록). 8자 미만 인용과 원문에 있는 인용은 그대로 둔다.
    """
    hay = [normalize_ws(x) for x in sources if x]
    joined = " ".join(hay)
    bad: list[str] = []

    def repl(m: re.Match[str]) -> str:
        inner = normalize_ws(next(g for g in m.groups() if g is not None))
        if len(inner) < MIN_CHECKED_QUOTE_CHARS or inner in joined or any(inner in h for h in hay):
            return m.group(0)
        bad.append(inner)
        return pointer

    out = _QUOTE_RE.sub(repl, text)
    if bad:
        out = re.sub(r"[ \t]{2,}", " ", out)
        out = re.sub(r"\s+([.,!?)])", r"\1", out).strip()
    return out, bad


_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+")


def _drop_bad_quotes(text: str, sources: Sequence[str]) -> tuple[str, list[str]]:
    """원문에 없는 인용이 든 **문장을 통째로** 뺀다 (A47). 인용 자리만 바꾸면 남은 문장이 말이 안 된다."""
    out, bad = _scrub_quotes(text, sources, "\x00")
    if bad:
        out = " ".join(s for s in _SENT_SPLIT.split(out) if "\x00" not in s).strip()
    return out, bad


def _quote_reason(bad: list[str], where: str) -> str:
    shown = ", ".join(f"“{b[:30]}{'…' if len(b) > 30 else ''}”" for b in bad)
    return f"{where}에 없는 인용을 지움: {shown}"


def _posting_texts(posting: Posting | None) -> list[str]:
    return [s.text for s in posting.sentences] if posting is not None else []


# ================================================================ F3 신호 이름·묶기


TRIM_MAX_LINES = 800  # 이보다 긴 복붙은 앞부분만 보낸다 (공고 본문은 보통 앞쪽에 있다)
TRIM_LINE_CHARS = 160  # 줄마다 보내는 최대 글자 (범위만 고르면 되므로 짧게)


def _capture_block(lines: Sequence[CaptureLine]) -> str:
    out = []
    for ln in lines[:TRIM_MAX_LINES]:
        marks = []
        if ln.repeat:
            marks.append("{반복}")
        if ln.breaker:
            marks.append("{추천표지}")
        if ln.chrome:
            marks.append("{사이트문구}")
        if ln.heading:
            marks.append(f"{{제목:{SECTION_LABELS.get(ln.heading, ln.heading)}}}")
        text = ln.text if len(ln.text) <= TRIM_LINE_CHARS else ln.text[:TRIM_LINE_CHARS] + "…"
        out.append(f"[{ln.no}] {text}" + (" " + " ".join(marks) if marks else ""))
    return "\n".join(out)


def ai_trim_posting(provider: LLMProvider, lines: Sequence[CaptureLine], engine: Bounds) -> Enriched[Bounds]:
    """붙여넣은 페이지에서 공고 본문 줄 범위를 LLM이 고른다 (A34). 범위만 받고 자르기는 코드가 한다.

    범위가 맞지 않거나(겹침·밖), 본문이 짧거나 섹션 제목이 없으면 규칙 결과(engine)로 돌아간다.
    """
    user = "## 붙여넣은 글 (줄 번호)\n" + _capture_block(lines)
    try:
        draft = _call(provider, "trim_posting", "trim_posting", user, TrimDraft, max_tokens=800)
    except _Fallback as f:
        return Enriched(engine, notices=[f.notice])
    as_range = lambda rs: [LineRange(start=r.start, end=r.end) for r in rs]  # noqa: E731
    bounds = Bounds(
        body=as_range(draft.body), highlights=as_range(draft.highlights), tags=as_range(draft.tags),
        title_line=draft.title_line, company_line=draft.company_line,
    )
    label = STEP_LABELS["trim_posting"]
    bounds, dropped = tidy_bounds(list(lines), bounds)
    problem = check_bounds(list(lines), bounds)
    if problem:
        return Enriched(engine, notices=[ERROR_NOTICE.format(step=label, reason=problem)])
    notices = [f"{label}: AI가 고른 {'·'.join(dropped)} 범위가 맞지 않아 그 항목은 뺐어요."] if dropped else []
    return Enriched(bounds, used_ai=True, notices=notices)


def ai_name_signals(
    provider: LLMProvider,
    posting: Posting,
    judgements: Sequence[SentenceJudgement],
    signals: list[Signal],
    *,
    score_fn: ScoreFn,
) -> Enriched[list[Signal]]:
    """LLM이 문장을 다시 묶고 이름만 붙인다. 점수·강도는 score_fn으로 코드가 다시 계산한다."""
    user = (
        "## 공고 문장\n" + _posting_block(posting, judgements)
        + "\n\n## 프로그램이 먼저 묶은 신호\n" + (_signals_block(signals) or "(없음)")
    )
    try:
        draft = _call(provider, "name_signals", "name_signals", user, SignalsDraft)
    except _Fallback as f:
        return Enriched(signals, notices=[f.notice])

    known = posting.ids()
    cls = {j.sent_id: j.cls for j in judgements}
    sources = _posting_texts(posting)
    used: set[str] = set()
    violations: list[Violation] = []
    # (점수, 강도 내역, 이름, 문장 ID, 누가 묶었나)
    scored: list[tuple[int, dict[str, int], str, list[str], Literal["engine", "ai"], str, str]] = []
    for i, g in enumerate(draft.signals, 1):
        item = f"AI신호{i}:{g.name}"
        unknown = [s for s in g.sent_ids if s not in known]
        if unknown:
            violations.append(Violation(rule="V1", item_id=item, reason=f"공고에 없는 문장 ID: {', '.join(unknown)}"))
            continue
        ids = [s for s in _dedupe(g.sent_ids) if s not in used]
        if not ids:
            continue
        # V4: 신호는 고유 문장으로만 이룬다. 정보·공통 문장은 묶음에서 빼고 점수에도 넣지 않는다.
        unique_ids = [s for s in ids if cls.get(s) == "unique"]
        if not unique_ids:
            violations.append(Violation(rule="V4", item_id=item, reason="고유 근거 문장 없음 (정보·공통 문장만)"))
            continue
        score, breakdown = score_fn(unique_ids)
        if score < MEDIUM_MIN:
            continue  # PRD §5.1: 2점 이하 제외 (위반이 아니라 규칙상 탈락)
        name, bad = _scrub_quotes(g.name.strip(), sources, "")
        if bad:
            violations.append(Violation(rule="V1", item_id=item, reason=_quote_reason(bad, "공고")))
        if not name:
            name = f"고유 신호 {i}"
        used.update(unique_ids)
        # 의미·할 일은 해석 문장이라 인용이 아니어야 한다: 공고에 없는 따옴표 인용은 지운다.
        meaning, bad_m = _scrub_quotes(g.meaning.strip(), sources, "")
        action, bad_a = _scrub_quotes(g.action.strip(), sources, "")
        if bad_m or bad_a:
            violations.append(Violation(rule="V1", item_id=item, reason=_quote_reason(bad_m + bad_a, "공고")))
        scored.append((score, breakdown, name, unique_ids, "ai", meaning, action))

    if not scored:
        label = STEP_LABELS["name_signals"]
        return Enriched(signals, violations=violations,
                        notices=[ERROR_NOTICE.format(step=label, reason="쓸 수 있는 신호 없음")])

    # C3 보장: AI가 다시 묶으면서 빠뜨린 엔진 신호의 고유 문장은 엔진 신호로 되살린다.
    # (엔진 신호 전체가 빠졌으면 그대로, 일부만 빠졌으면 남은 문장으로 점수를 다시 매긴다)
    for sg in signals:
        rest = [s for s in sg.sent_ids if s not in used and cls.get(s) == "unique"]
        if not rest:
            continue
        if rest == list(sg.sent_ids):
            score, breakdown = sg.score, dict(sg.breakdown)
        else:
            score, breakdown = score_fn(rest)
            if score < MEDIUM_MIN:
                continue
        used.update(rest)
        scored.append((score, breakdown, sg.name, rest, "engine", "", ""))

    scored.sort(key=lambda t: -t[0])  # 안정 정렬: 같은 점수는 AI 순서 → 되살린 엔진 신호
    out = [
        Signal(
            signal_id=f"S{n}",
            name=name,
            sent_ids=ids,
            score=score,
            level="strong" if score >= STRONG_MIN else "medium",
            breakdown=breakdown,
            named_by=by,
            meaning=meaning,
            action=action,
        )
        for n, (score, breakdown, name, ids, by, meaning, action) in enumerate(scored, 1)
    ]
    return Enriched(out, used_ai=True, violations=violations)


# ================================================================ F4 진단


MAX_FOCUS_CHARS = 40
_PLAIN_NOTE = {
    "proven": "이 신호와 이어지는 경험이 내 자료에 적혀 있어요.",
    "partial": "이 신호와 일부만 이어지는 경험이 내 자료에 적혀 있어요.",
    "missing": "내 자료에서 이 신호와 이어지는 줄을 찾지 못했어요.",
}


def ai_diagnose(
    provider: LLMProvider,
    signals: Sequence[Signal],
    posting: Posting,
    materials: Materials | None,
    engine_diagnoses: list[Diagnosis],
) -> Enriched[list[Diagnosis]]:
    if materials is None or not materials.lines or not signals:
        return Enriched(engine_diagnoses)
    user = (
        "## 신호\n" + _signals_block(signals, posting)
        + "\n\n## 지원자 자료 (줄 번호: 내용)\n" + _materials_block(materials)
    )
    try:
        draft = _call(provider, "diagnose", "diagnose", user, DiagnosesDraft)
    except _Fallback as f:
        return Enriched(engine_diagnoses, notices=[f.notice])

    line_ids = {ln.line_id for ln in materials.lines}
    sources = [*_posting_texts(posting), *(ln.text for ln in materials.lines), *(sg.name for sg in signals)]
    labels = {ln.line_id for ln in materials.lines if is_label_line(ln.text)}
    engine_by = {d.signal_id: d for d in engine_diagnoses}
    ai_by: dict[str, DiagnosisDraft] = {}
    for d in draft.diagnoses:
        ai_by.setdefault(d.signal_id, d)

    out: list[Diagnosis] = []
    violations: list[Violation] = []
    used_ai = False
    for sg in signals:
        d = ai_by.get(sg.signal_id)
        fallback = engine_by.get(sg.signal_id) or Diagnosis(signal_id=sg.signal_id, verdict="missing")
        if d is None:
            out.append(fallback)
            continue
        ids = _dedupe(d.line_ids)
        bad = [i for i in ids if i not in line_ids]
        ids = [i for i in ids if i not in labels]  # 소제목·링크뿐인 줄은 근거가 아니다 (A47)
        if d.verdict in ("proven", "partial") and (not ids or bad):
            reason = "근거 줄 없음" if not ids else f"없는 줄 번호: {', '.join(map(str, bad))}"
            violations.append(Violation(rule="V5", item_id=f"진단:{sg.signal_id}", reason=reason))
            out.append(fallback)
            continue
        line_ids_out = [] if d.verdict == "missing" else ids
        note, bad = _drop_bad_quotes(d.note.strip(), sources)
        gap, bad_gap = _drop_bad_quotes(d.gap.strip(), sources)
        bad += bad_gap
        if not note:
            note = _PLAIN_NOTE[d.verdict]
        focus = d.focus.strip()
        if not 2 <= len(focus) <= MAX_FOCUS_CHARS or focus not in note:
            focus = ""  # 설명에 그대로 있는 구절만 칠한다
        if bad:
            violations.append(Violation(rule="V5", item_id=f"진단:{sg.signal_id}",
                                        reason=_quote_reason(bad, "공고·내 자료")))
        out.append(
            Diagnosis(
                signal_id=sg.signal_id,
                verdict=d.verdict,
                line_ids=line_ids_out,
                note=note,
                gap=gap,
                focus=focus,
                judged_by="ai",
            )
        )
        used_ai = True
    return Enriched(out, used_ai=used_ai, violations=violations)


# ================================================================ F5 제안


def _proposal_violation(p: ProposalDraft, sig_ids: set[str], fact_ids: set[str]) -> str | None:
    unknown_s = [s for s in p.signal_ids if s not in sig_ids]
    if unknown_s:
        return f"없는 신호 ID: {', '.join(unknown_s)}"
    unknown_f = [f for f in p.fact_ids if f not in fact_ids]
    if unknown_f:
        return f"없는 사실 ID: {', '.join(unknown_f)}"
    if len([c for c in p.minimum if c.strip()]) < MIN_MINIMUM_CRITERIA:
        return f"최소 버전 완료 기준이 {MIN_MINIMUM_CRITERIA}개 미만"
    if len([c for c in p.extension if c.strip()]) < MIN_EXTENSION_CRITERIA:
        return "확장 기준 없음"
    return None


def _scrub_proposal(p: ProposalDraft, sources: Sequence[str]) -> tuple[ProposalDraft, list[str]]:
    pointer = f"(근거 신호 {', '.join(p.signal_ids)})"
    bad_all: list[str] = []
    update: dict[str, Any] = {}
    for fld in ("title", "one_liner", "why"):
        text, bad = _scrub_quotes(getattr(p, fld), sources, "" if fld == "title" else pointer)
        if bad:
            bad_all += bad
            update[fld] = text if len(text) >= 2 else pointer
    # 산출물·완료 기준도 화면에 나간다 (A33). 제안 자신의 제목을 따옴표로 부르는 것은 인용이 아니다.
    item_sources = [*sources, update.get("title", p.title)]
    for fld in ("deliverables", "minimum", "extension"):
        items: list[str] = []
        changed = False
        for it in getattr(p, fld):
            text, bad = _scrub_quotes(it, item_sources, "")
            if bad:
                bad_all += bad
                changed = True
                text = text if len(text) >= 2 else pointer  # 항목 수는 줄이지 않는다 (V7 최소 기준 수)
            items.append(text)
        if changed:
            update[fld] = items
    return (p.model_copy(update=update) if update else p), bad_all


def ai_propose(
    provider: LLMProvider,
    signals: Sequence[Signal],
    diagnoses: Sequence[Diagnosis],
    facts: Sequence[Fact],
    engine_proposals: list[Proposal],
    *,
    has_materials: bool | None = None,
    posting: Posting | None = None,
    materials: Materials | None = None,
) -> Enriched[list[Proposal]]:
    """posting을 주면 title·one_liner·why·산출물·완료 기준의 따옴표 인용을 공고(·내 자료·신호 이름·동향 인용)와 대조한다."""
    if has_materials is None:
        has_materials = bool(diagnoses)
    if not signals:
        return Enriched(engine_proposals)
    parts = ["## 신호\n" + _signals_block(signals)]
    if diagnoses:
        parts.append("## 자료 진단\n" + "\n".join(
            f"{d.signal_id}: {d.verdict}" + (f" — {' '.join(x for x in (d.note, d.gap) if x)}" if d.note or d.gap else "") for d in diagnoses))
    if facts:
        parts.append("## 회사 동향 사실\n" + "\n".join(f"{f.fact_id} ({f.published_at}) {f.summary}" for f in facts))
    parts.append("## 지원자 자료\n" + ("있음 (보강 제안 1개 이상 필요)" if has_materials else "없음"))
    try:
        draft = _call(provider, "propose", "propose", "\n\n".join(parts), ProposalsDraft, max_tokens=3000)
    except _Fallback as f:
        return Enriched(engine_proposals, notices=[f.notice])

    sig_ids = {s.signal_id for s in signals}
    fact_ids = {f.fact_id for f in facts}
    quote_sources = [
        *_posting_texts(posting), *(ln.text for ln in (materials.lines if materials else [])),
        *(s.name for s in signals), *(f.quote for f in facts), *(f.summary for f in facts),
    ]
    violations: list[Violation] = []
    valid: list[ProposalDraft] = []
    for i, raw in enumerate(draft.proposals, 1):
        title = str(raw.get("title", "")) if isinstance(raw, dict) else ""
        item = f"AI제안{i}" + (f":{title}" if title else "")
        try:
            p = ProposalDraft.model_validate(raw)
        except ValidationError:
            violations.append(Violation(rule="V7", item_id=item, reason="제안 형식 오류"))
            continue
        reason = _proposal_violation(p, sig_ids, fact_ids)
        if reason:
            violations.append(Violation(rule="V7", item_id=item, reason=reason))
            continue
        if posting is not None:
            p, bad = _scrub_proposal(p, quote_sources)
            if bad:
                violations.append(Violation(rule="V1", item_id=item, reason=_quote_reason(bad, "공고")))
        valid.append(p)
    valid = valid[:PROPOSAL_COUNT]

    chosen: list[Proposal] = [
        Proposal(proposal_id="", **p.model_dump(include=set(Proposal.model_fields) - {"proposal_id"}))
        for p in valid
    ]
    used_ai = bool(chosen)
    notices: list[str] = []

    if has_materials and chosen and not any(p.kind == "reinforce" for p in chosen):
        violations.append(Violation(rule="V7", item_id="AI제안", reason="자료가 있는데 보강 제안(reinforce)이 없음"))
        engine_reinforce = next((p for p in engine_proposals if p.kind == "reinforce"), None)
        if engine_reinforce is not None:
            if len(chosen) >= PROPOSAL_COUNT:
                chosen.pop()
            chosen.append(engine_reinforce.model_copy())

    if len(chosen) < PROPOSAL_COUNT:
        titles = {p.title for p in chosen}
        for ep in engine_proposals:
            if len(chosen) >= PROPOSAL_COUNT:
                break
            if ep.title not in titles:
                chosen.append(ep.model_copy())
                titles.add(ep.title)
        if used_ai:
            notices.append("AI 제안 일부가 검증에 걸려 기본 제안으로 채웠습니다.")
        else:
            notices.append(ERROR_NOTICE.format(step=STEP_LABELS["propose"], reason="검증을 통과한 제안 없음"))
            return Enriched(engine_proposals, violations=violations, notices=notices)

    for n, p in enumerate(chosen, 1):
        p.proposal_id = f"P{n}"
    return Enriched(chosen, used_ai=used_ai, violations=violations, notices=notices)


# ================================================================ F8 고쳐 쓰기 (V6)

# invented_tokens(V6)·normalize_ws·months_before는 verify.py 한 곳에 두고 가져다 쓴다.


def ai_rewrite(
    provider: LLMProvider,
    signals: Sequence[Signal],
    materials: Materials | None,
) -> Enriched[list[Rewrite]]:
    """AI 전용 단계. 실패하면 빈 목록."""
    if materials is None or not materials.lines or not signals:
        return Enriched([])
    user = "## 신호\n" + _signals_block(signals) + "\n\n## 지원자 자료 (줄 번호: 내용)\n" + _materials_block(materials)
    try:
        draft = _call(provider, "rewrite", "rewrite", user, RewritesDraft)
    except _Fallback as f:
        return Enriched([], notices=[f.notice])

    sig_ids = {s.signal_id for s in signals}
    out: list[Rewrite] = []
    violations: list[Violation] = []
    seen_lines: set[int] = set()
    for r in draft.rewrites:
        item = f"고쳐쓰기:{r.line_id}"
        original = materials.text_of(r.line_id)
        if original is None:
            violations.append(Violation(rule="V6", item_id=item, reason="없는 줄 번호"))
            continue
        if r.line_id in seen_lines:
            continue
        bad = invented_tokens(r.after, original)
        if bad:
            violations.append(Violation(rule="V6", item_id=item, reason=f"원래 줄에 없는 기술명·숫자: {', '.join(bad)}"))
            continue
        seen_lines.add(r.line_id)
        out.append(Rewrite(line_id=r.line_id, after=r.after.strip(),
                           signal_ids=[s for s in _dedupe(r.signal_ids) if s in sig_ids]))
    return Enriched(out, used_ai=bool(out), violations=violations)


# ================================================================ F6 대화


CHAT_MAX_SENTENCES = 400  # 공고 전체를 넘기되, 비정상적으로 긴 입력은 여기서 자른다
CHAT_FALLBACK_NOTICE = "AI 답이 근거 확인을 통과하지 못해 기본 답을 보여 드려요."


def _chat_context(posting: Posting, priority: Sequence[str]) -> str:
    """공고 전체를 섹션별로. 소제목 같은 줄은 ID 없이 '(소제목)'으로 보여 준다 (근거로 못 쓴다)."""
    from jdlens.engine.chat import is_heading_like

    keep = set(priority)
    sents = list(posting.sentences)
    if len(sents) > CHAT_MAX_SENTENCES:
        head = sents[:CHAT_MAX_SENTENCES]
        sents = head + [s for s in sents[CHAT_MAX_SENTENCES:] if s.sent_id in keep]
    lines: list[str] = []
    prev: str | None = None
    for s in sents:
        if s.section != prev:
            lines.append(f"### {SECTION_LABELS[s.section]}")
            prev = s.section
        if is_heading_like(s.text):
            lines.append(f"(소제목) {s.text}")
        else:
            lines.append(f"[{s.sent_id}] {s.text}")
    return "\n".join(lines)


def ai_chat(
    provider: LLMProvider,
    question: str,
    posting: Posting,
    retrieved_sent_ids: Sequence[str],
    engine_answer: ChatAnswer,
) -> Enriched[ChatAnswer]:
    """공고 전체를 근거 후보로 주고 AI가 답한다 (DECISION A17).

    retrieved_sent_ids 는 엔진이 낱말로 고른 '먼저 볼 문장'일 뿐이다. 비어 있어도 AI를 부른다
    (질문 낱말이 공고에 그대로 없을 때가 AI가 가장 필요한 때다)."""
    from jdlens.engine.chat import is_heading_like

    if not posting.sentences:
        return Enriched(engine_answer)
    priority = [s for s in _dedupe(retrieved_sent_ids) if posting.text_of(s) is not None]
    user = "## 공고 전체\n" + _chat_context(posting, priority)
    if priority:
        user += "\n\n## 먼저 볼 문장 (질문과 낱말이 겹치는 후보)\n" + ", ".join(f"[{s}]" for s in priority)
    user += f"\n\n## 질문\n{question}"
    try:
        draft = _call(provider, "chat", "chat", user, ChatDraft, max_tokens=800)
    except _Fallback as f:
        return Enriched(engine_answer, notices=[f.notice])

    known = posting.ids()
    ids = _dedupe(draft.sent_ids)
    unknown = [s for s in ids if s not in known]
    if unknown:
        v = Violation(rule="V1", item_id="대화", reason=f"공고에 없는 문장 ID: {', '.join(unknown)}")
        return Enriched(engine_answer, violations=[v], notices=[CHAT_FALLBACK_NOTICE])
    ids = [s for s in ids if not is_heading_like(posting.text_of(s) or "")]  # 소제목은 근거 칩으로 쓰지 않는다
    if draft.found and not ids:
        v = Violation(rule="V1", item_id="대화", reason="근거 문장 ID 없는 답")
        return Enriched(engine_answer, violations=[v], notices=[CHAT_FALLBACK_NOTICE])
    violations: list[Violation] = []
    pointer = f"(근거 문장 {', '.join(ids)})" if ids else ""
    text, bad = _scrub_quotes(draft.answer.strip(), _posting_texts(posting), pointer)
    if bad:
        violations.append(Violation(rule="V1", item_id="대화", reason=_quote_reason(bad, "공고")))
        if len(re.sub(r"\(근거 문장[^)]*\)", "", text).strip()) < 2:  # 남은 말이 없으면 엔진 답
            return Enriched(engine_answer, violations=violations, notices=[CHAT_FALLBACK_NOTICE])
    ans = ChatAnswer(question=question, answer=text, sent_ids=ids if draft.found else [],
                     found=draft.found, answered_by="ai")
    return Enriched(ans, used_ai=True, violations=violations)


# ================================================================ F7 동향 (V2·V3)

MAX_QUERIES = 2  # 첫째는 정해 둔 사이트에서, 둘째는 모자랄 때 전체 웹에서
MAX_OPEN = 5  # 한 번 찾을 때 여는 페이지 (여는 데는 비용이 들지 않는다)
MAX_ARTICLES = 3  # 요약에 보내는 기사 (화면에 보이는 사실도 3개)
ENOUGH_ARTICLES = 2  # 이보다 적게 찾으면 전체 웹에서 한 번 더 찾는다
MAX_FACTS = 3
MIN_QUOTE_CHARS = 10
PAGE_CHARS_FOR_LLM = 6000


def _find_articles(
    provider: LLMProvider,
    web: WebTools,
    query: str,
    company: str,
    today: date,
    *,
    domains: Sequence[str] | None,
    seen: set[str],
) -> dict[str, dict]:
    """검색 1회 → 고르기 → 열기 → 요약에 쓸 수 있는 기사만. 본 URL은 seen에 더한다.

    여러 곳에서 동시에 불러도 되는 것은 web.fetch_page뿐이라, 페이지 열기만 함께 한다."""
    label = STEP_LABELS["trends"]
    try:
        found = web.web_search(query, domains)
    except BudgetExceeded:
        raise _Fallback(BUDGET_NOTICE.format(step=label)) from None
    except Exception:  # noqa: BLE001 — 검색 실패는 못 찾은 것으로 본다
        return {}
    results: dict[str, dict] = {}
    for r in recent_results(found, today):
        url = str(r.get("url") or "")
        if url and url not in seen and url not in results:
            results[url] = r
    seen.update(results)
    if not results:
        return {}

    listing = "\n".join(_result_line(u, r) for u, r in results.items())
    pick = _call(provider, "trends_pick", "trends", f"## 회사\n{company}\n\n## 검색 결과\n{listing}",
                 PickDraft, max_tokens=500)
    urls = [u for u in _dedupe(pick.urls) if u in results][:MAX_OPEN]

    def fetch(url: str) -> dict:
        try:
            return web.fetch_page(url)
        except Exception:  # noqa: BLE001 — 못 연 페이지는 건너뛴다
            return {}

    with ThreadPoolExecutor(max_workers=MAX_OPEN) as pool:
        pages = dict(zip(urls, pool.map(fetch, urls)))
    return {u: p for u, p in pages.items()
            if usable(p, today) and is_about(company, str(results[u].get("title") or ""), p["text"])}


def find_news(
    provider: LLMProvider, web: WebTools, company: str, signals: Sequence[Signal], today: date,
    cache: NewsCache | None = None,
) -> dict[str, dict]:
    """요약에 쓸 기사 (A48): 검색어 → 정해 둔 사이트에서 찾기 → 모자라면 전체 웹. 아무것도 못 찾고 막히면 _Fallback.

    신호는 검색어를 정하는 데만 쓴다. 그래서 AI가 신호를 정리하는 동안 규칙이 만든 신호로 먼저 돌 수 있다 (A53)."""
    pages = cache.get(company, today) if cache is not None else None
    if pages:
        reuse = getattr(web, "reuse", None)
        if reuse is not None:
            reuse(pages)
        return pages
    q = _call(provider, "trends_queries", "trends",
              f"## 회사\n{company}\n\n## 오늘\n{today.isoformat()}\n\n## 공고 신호\n{_signals_block(signals) or '(없음)'}",
              QueriesDraft, max_tokens=300)
    queries = [s.strip() for s in _dedupe(q.queries) if s.strip()][:MAX_QUERIES] or [company]
    seen: set[str] = set()
    pages = _find_articles(provider, web, queries[0], company, today, domains=NEWS_SITES, seen=seen)
    if len(pages) < ENOUGH_ARTICLES:
        try:
            pages |= _find_articles(provider, web, queries[-1], company, today, domains=None, seen=seen)
        except _Fallback:
            if not pages:  # 이미 찾은 기사가 있으면 그것으로 마친다
                raise
    pages = dict(list(pages.items())[:MAX_ARTICLES])
    if cache is not None:
        cache.put(company, today, pages)
    return pages


def ai_trends(
    provider: LLMProvider,
    web: WebTools | None,
    company: str | None,
    signals: Sequence[Signal],
    today: date,
    *,
    cache: NewsCache | None = None,
    found: Callable[[], dict[str, dict]] | None = None,
    focus: bool = True,
) -> Enriched[Trends]:
    """AI 전용 단계 (A48): 기사 찾기(find_news) → 사실 추출 → V2·V3 검사.

    cache가 있으면 같은 회사의 기사를 그날 동안 다시 쓴다. 사실과 가설은 공고마다 새로 쓴다.
    found: 먼저 시작해 둔 find_news의 결과를 기다려 돌려준다 (A53). 없으면 여기서 찾는다.
    focus: 기사에서 회사 이름·신호 낱말이 나오는 문단만 보낸다 (A58). 끄면 앞에서부터 자른다 (비교용)."""
    label = STEP_LABELS["trends"]
    if web is None or not company:
        reason = "웹 도구 없음" if web is None else "회사 이름 없음"
        return Enriched(Trends(), notices=[f"{label}: {reason}으로 건너뛰었습니다."])
    sig_text = _signals_block(signals) or "(없음)"
    run = str(getattr(provider, "run_id", "-"))
    try:
        pages = found() if found is not None else find_news(provider, web, company, signals, today, cache)
        if not pages:
            return Enriched(Trends(), notices=[f"{label}: 최근 12개월 안의 기사를 찾지 못했습니다."])

        terms = focus_terms(s.name for s in signals)
        bodies = {u: focus_text(p["text"], company, terms) if focus else p["text"] for u, p in pages.items()}
        bodies = {u: normalize_ws(b)[:PAGE_CHARS_FOR_LLM] for u, b in bodies.items()}
        page_block = "\n\n".join(f"### URL: {u}\n{b}" for u, b in bodies.items())
        trace.step(run, "trends_input", focus=focus, pages=len(pages),
                   page_chars=sum(len(p["text"]) for p in pages.values()), sent_chars=sum(map(len, bodies.values())))
        draft = _call(provider, "trends", "trends",
                      f"## 회사\n{company}\n\n## 공고 신호\n{sig_text}\n\n## 이번에 읽은 페이지\n{page_block}",
                      TrendsDraft, max_tokens=2000)
    except _Fallback as f:
        return Enriched(Trends(), notices=[f.notice])

    out = _check_trends(draft, pages, signals, today)
    rules = [v.rule for v in out.violations]
    trace.step(run, "trends_check", focus=focus, drafted=len(draft.facts), facts=len(out.value.facts),
               hypotheses=len(out.value.hypotheses), v1=rules.count("V1"), v2=rules.count("V2"), v3=rules.count("V3"))
    return out


def _check_trends(draft: TrendsDraft, pages: dict[str, dict], signals: Sequence[Signal], today: date) -> Enriched[Trends]:
    violations: list[Violation] = []
    year_ago = months_before(today, 12)
    half_year_ago = months_before(today, 6)
    kept: list[tuple[date, str | None, FactDraft, bool]] = []
    for i, f in enumerate(draft.facts, 1):
        ref = f.ref or f"F{i}"
        item = f"동향:{ref}"
        page = pages.get(f.url)
        if page is None:
            violations.append(Violation(rule="V2", item_id=item, reason="이번 분석에서 읽은 페이지가 아님"))
            continue
        quote = normalize_ws(f.quote)
        if len(quote) < MIN_QUOTE_CHARS:
            violations.append(Violation(rule="V2", item_id=item, reason=f"인용이 {MIN_QUOTE_CHARS}자 미만"))
            continue
        if quote not in normalize_ws(page.get("text", "")):
            violations.append(Violation(rule="V2", item_id=item, reason="인용이 페이지 본문에 없음"))
            continue
        published = _to_date(page.get("published_at"))  # LLM이 쓴 날짜가 아니라 페이지에서 읽은 날짜
        if published is None:
            violations.append(Violation(rule="V3", item_id=item, reason="페이지 날짜 없음"))
            continue
        if published < year_ago:
            violations.append(Violation(rule="V3", item_id=item, reason=f"12개월 초과 ({published})"))
            continue
        kept.append((published, ref, f, published < half_year_ago))

    kept.sort(key=lambda t: t[0], reverse=True)
    kept = kept[:MAX_FACTS]
    ref_map: dict[str, str] = {}
    facts: list[Fact] = []
    for n, (published, ref, f, stale) in enumerate(kept, 1):
        fid = f"T{n}"
        if ref:
            ref_map[ref] = fid
        facts.append(Fact(fact_id=fid, summary=f.summary.strip(), url=f.url, published_at=published,
                          quote=normalize_ws(f.quote), stale=stale))

    sig_ids = {s.signal_id for s in signals}
    fact_ids = {f.fact_id for f in facts}
    hyps: list[Hypothesis] = []
    for i, h in enumerate(draft.hypotheses, 1):
        based = [ref_map.get(b, b) for b in _dedupe(h.based_on)]
        unknown = [b for b in based if b not in sig_ids and b not in fact_ids]
        if unknown or not based:
            reason = "근거 ID 없음" if not based else f"없는 근거 ID: {', '.join(unknown)}"
            violations.append(Violation(rule="V1", item_id=f"{P_HYP}AI{i}", reason=reason))
            continue
        hyps.append(Hypothesis(hypothesis_id=f"H{len(hyps) + 1}", text=h.text.strip(), based_on=based))

    return Enriched(Trends(facts, hyps), used_ai=bool(facts or hyps), violations=violations)


__all__ = [
    "Enriched", "Trends", "ScoreFn", "BUDGET_NOTICE", "ERROR_NOTICE",
    "ai_name_signals", "ai_diagnose", "ai_propose", "ai_rewrite", "ai_chat", "ai_trends", "find_news",
    "invented_tokens", "normalize_ws", "schema_of",
    "SignalsDraft", "DiagnosesDraft", "ProposalsDraft", "ProposalDraft", "RewritesDraft", "ChatDraft",
    "QueriesDraft", "PickDraft", "TrendsDraft",
]
