"""AI 보강 단계 (PRD F3~F8, §6 V1~V7, DECISION A2·A3).

각 함수는 엔진 결과와 공급자를 받아 **보강된 결과 또는 엔진 결과**를 `Enriched`로 돌려준다.
- LLM 출력은 여기서 정의한 *Draft 모델로 검증한다. Draft에는 공고·내 자료 인용 필드가 없다.
- 그다음 포인터(문장 ID, 줄 번호, 신호 ID, 사실 ID)를 코드로 검사한다.
- 검사에 걸린 항목은 빼고 `violations`에 남긴다 (화면의 "제외 n건").
- 예산 초과·공급자 오류·형식 오류는 `notices`에 안내를 남기고 엔진 결과로 돌아간다.
- 어떤 경우에도 호출자에게 예외를 던지지 않는다.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from jdlens.ai import prompts
from jdlens.ai.provider import BudgetExceeded, LLMProvider, WebTools, _to_date
from jdlens.models import (
    PREP_SCOPES,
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


class SignalsDraft(_Draft):
    signals: list[SignalDraft] = Field(min_length=1)


class DiagnosisDraft(_Draft):
    signal_id: str
    verdict: Literal["proven", "partial", "missing"]
    line_ids: list[int] = Field(default_factory=list, description="근거 줄 번호")
    note: str = Field(default="", max_length=300)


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
    weekly_plan: list[str] = Field(min_length=1)
    done_criteria: list[str]
    weeks: int = Field(ge=1, le=3)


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
    "name_signals": "신호 이름 붙이기",
    "diagnose": "내 자료 진단",
    "propose": "포트폴리오 제안",
    "rewrite": "이력서 고쳐 쓰기",
    "chat": "공고와 대화",
    "trends": "회사 동향",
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


# ================================================================ F3 신호 이름·묶기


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
    used: set[str] = set()
    violations: list[Violation] = []
    scored: list[tuple[int, dict[str, int], SignalDraft, list[str]]] = []
    for i, g in enumerate(draft.signals, 1):
        item = f"AI신호{i}:{g.name}"
        unknown = [s for s in g.sent_ids if s not in known]
        if unknown:
            violations.append(Violation(rule="V1", item_id=item, reason=f"공고에 없는 문장 ID: {', '.join(unknown)}"))
            continue
        ids = [s for s in _dedupe(g.sent_ids) if s not in used]
        if not ids:
            continue
        if all(cls.get(s) == "common" for s in ids):
            violations.append(Violation(rule="V4", item_id=item, reason="근거 문장이 모두 공통 판정"))
            continue
        score, breakdown = score_fn(ids)
        if score < MEDIUM_MIN:
            continue  # PRD §5.1: 2점 이하 제외 (위반이 아니라 규칙상 탈락)
        used.update(ids)
        scored.append((score, breakdown, g, ids))

    if not scored:
        label = STEP_LABELS["name_signals"]
        return Enriched(signals, violations=violations,
                        notices=[ERROR_NOTICE.format(step=label, reason="쓸 수 있는 신호 없음")])

    scored.sort(key=lambda t: -t[0])  # 안정 정렬: 같은 점수는 LLM 순서
    out = [
        Signal(
            signal_id=f"S{n}",
            name=g.name.strip(),
            sent_ids=ids,
            score=score,
            level="strong" if score >= STRONG_MIN else "medium",
            breakdown=breakdown,
            named_by="ai",
        )
        for n, (score, breakdown, g, ids) in enumerate(scored, 1)
    ]
    return Enriched(out, used_ai=True, violations=violations)


# ================================================================ F4 진단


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
        if d.verdict in ("proven", "partial") and (not ids or bad):
            reason = "근거 줄 없음" if not ids else f"없는 줄 번호: {', '.join(map(str, bad))}"
            violations.append(Violation(rule="V5", item_id=f"진단:{sg.signal_id}", reason=reason))
            out.append(fallback)
            continue
        out.append(
            Diagnosis(
                signal_id=sg.signal_id,
                verdict=d.verdict,
                line_ids=[] if d.verdict == "missing" else ids,
                note=d.note.strip(),
                judged_by="ai",
            )
        )
        used_ai = True
    return Enriched(out, used_ai=used_ai, violations=violations)


# ================================================================ F5 제안


def _proposal_violation(p: ProposalDraft, prep_weeks: int, sig_ids: set[str], fact_ids: set[str]) -> str | None:
    unknown_s = [s for s in p.signal_ids if s not in sig_ids]
    if unknown_s:
        return f"없는 신호 ID: {', '.join(unknown_s)}"
    unknown_f = [f for f in p.fact_ids if f not in fact_ids]
    if unknown_f:
        return f"없는 사실 ID: {', '.join(unknown_f)}"
    if len([c for c in p.done_criteria if c.strip()]) < 2:
        return "완료 기준이 2개 미만"
    if p.weeks > prep_weeks:
        return f"기간 {p.weeks}주 > 준비 기간 {prep_weeks}주"
    if len(p.weekly_plan) != p.weeks:
        return f"주차 계획 {len(p.weekly_plan)}개 ≠ 기간 {p.weeks}주"
    return None


def ai_propose(
    provider: LLMProvider,
    signals: Sequence[Signal],
    diagnoses: Sequence[Diagnosis],
    prep_weeks: int,
    facts: Sequence[Fact],
    engine_proposals: list[Proposal],
    *,
    has_materials: bool | None = None,
) -> Enriched[list[Proposal]]:
    if has_materials is None:
        has_materials = bool(diagnoses)
    if not signals:
        return Enriched(engine_proposals)
    parts = ["## 신호\n" + _signals_block(signals)]
    if diagnoses:
        parts.append("## 자료 진단\n" + "\n".join(
            f"{d.signal_id}: {d.verdict}" + (f" — {d.note}" if d.note else "") for d in diagnoses))
    if facts:
        parts.append("## 회사 동향 사실\n" + "\n".join(f"{f.fact_id} ({f.published_at}) {f.summary}" for f in facts))
    parts.append(f"## 준비 기간\n{prep_weeks}주 — 범위: {PREP_SCOPES.get(prep_weeks, '')}")
    parts.append("## 지원자 자료\n" + ("있음 (보강 제안 1개 이상 필요)" if has_materials else "없음"))
    try:
        draft = _call(provider, "propose", "propose", "\n\n".join(parts), ProposalsDraft, max_tokens=3000)
    except _Fallback as f:
        return Enriched(engine_proposals, notices=[f.notice])

    sig_ids = {s.signal_id for s in signals}
    fact_ids = {f.fact_id for f in facts}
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
        reason = _proposal_violation(p, prep_weeks, sig_ids, fact_ids)
        if reason:
            violations.append(Violation(rule="V7", item_id=item, reason=reason))
            continue
        valid.append(p)
    valid = valid[:3]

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
            if len(chosen) >= 3:
                chosen.pop()
            chosen.append(engine_reinforce.model_copy())

    if len(chosen) < 2:
        titles = {p.title for p in chosen}
        for ep in engine_proposals:
            if len(chosen) >= 2:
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

BLANK_RE = re.compile(r"\[채워 넣기:[^\]]*\]")
LATIN_RE = re.compile(r"[A-Za-z][A-Za-z0-9+#./\-]*")
NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*")


def invented_tokens(after: str, original: str) -> list[str]:
    """빈칸 밖에서 원래 줄에 없는 영문 기술명(2자 이상)·숫자를 돌려준다 (V6)."""
    body = BLANK_RE.sub(" ", after)
    orig_low = original.lower()
    orig_numbers = set(NUMBER_RE.findall(LATIN_RE.sub(" ", original)))
    bad: list[str] = []
    for tok in LATIN_RE.findall(body):
        tok = tok.rstrip(".-/")
        if len(tok) >= 2 and tok.lower() not in orig_low:
            bad.append(tok)
    # 영문 토큰 안의 숫자(k8s, Python3)는 토큰 검사로 이미 다뤘으므로 숫자 검사에서 뺀다
    for num in NUMBER_RE.findall(LATIN_RE.sub(" ", body)):
        if num not in orig_numbers:
            bad.append(num)
    return _dedupe(bad)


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


def ai_chat(
    provider: LLMProvider,
    question: str,
    posting: Posting,
    retrieved_sent_ids: Sequence[str],
    engine_answer: ChatAnswer,
) -> Enriched[ChatAnswer]:
    retrieved = [s for s in _dedupe(retrieved_sent_ids) if posting.text_of(s) is not None]
    if not retrieved:
        return Enriched(engine_answer)
    user = (
        f"## 질문\n{question}\n\n## 관련 공고 문장\n"
        + "\n".join(f"[{s}] {posting.text_of(s)}" for s in retrieved)
    )
    try:
        draft = _call(provider, "chat", "chat", user, ChatDraft, max_tokens=800)
    except _Fallback as f:
        return Enriched(engine_answer, notices=[f.notice])

    known = posting.ids()
    ids = _dedupe(draft.sent_ids)
    unknown = [s for s in ids if s not in known]
    if unknown:
        v = Violation(rule="V1", item_id="대화", reason=f"공고에 없는 문장 ID: {', '.join(unknown)}")
        return Enriched(engine_answer, violations=[v])
    if draft.found and not ids:
        v = Violation(rule="V1", item_id="대화", reason="근거 문장 ID 없는 답")
        return Enriched(engine_answer, violations=[v])
    ans = ChatAnswer(question=question, answer=draft.answer.strip(), sent_ids=ids if draft.found else [],
                     found=draft.found, answered_by="ai")
    return Enriched(ans, used_ai=True)


# ================================================================ F7 동향 (V2·V3)

MAX_QUERIES = 3
MAX_PAGES = 5
MAX_FACTS = 3
MIN_QUOTE_CHARS = 10
PAGE_CHARS_FOR_LLM = 6000


def normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _months_before(today: date, months: int) -> date:
    y, m = divmod(today.month - 1 - months, 12)
    year, month = today.year + y, m + 1
    day = today.day
    while True:
        try:
            return date(year, month, day)
        except ValueError:
            day -= 1


def ai_trends(
    provider: LLMProvider,
    web: WebTools | None,
    company: str | None,
    signals: Sequence[Signal],
    today: date,
) -> Enriched[Trends]:
    """AI 전용 단계: 검색어 → 검색 → 페이지 고르기 → 열기 → 사실 추출 → V2·V3 검사."""
    label = STEP_LABELS["trends"]
    if web is None or not company:
        reason = "웹 도구 없음" if web is None else "회사 이름 없음"
        return Enriched(Trends(), notices=[f"{label}: {reason}으로 건너뛰었습니다."])
    sig_text = _signals_block(signals) or "(없음)"
    try:
        q = _call(provider, "trends_queries", "trends",
                  f"## 회사\n{company}\n\n## 공고 신호\n{sig_text}", QueriesDraft, max_tokens=300)
        queries = [s.strip() for s in _dedupe(q.queries) if s.strip()][:MAX_QUERIES]

        results: dict[str, dict] = {}
        for query in queries:
            try:
                for r in web.web_search(query):
                    url = str(r.get("url") or "")
                    if url and url not in results:
                        results[url] = r
            except BudgetExceeded:
                raise _Fallback(BUDGET_NOTICE.format(step=label)) from None
            except Exception:  # noqa: BLE001 — 검색 하나 실패는 건너뛴다
                continue
        if not results:
            return Enriched(Trends(), notices=[f"{label}: 검색 결과가 없어 건너뛰었습니다."])

        listing = "\n".join(f"- {u} | {r.get('title', '')} | {r.get('snippet', '')}" for u, r in results.items())
        pick = _call(provider, "trends_pick", "trends", f"## 검색 결과\n{listing}", PickDraft, max_tokens=500)
        urls = [u for u in _dedupe(pick.urls) if u in results][:MAX_PAGES]

        pages: dict[str, dict] = {}
        for url in urls:
            try:
                page = web.fetch_page(url)
            except BudgetExceeded:
                raise _Fallback(BUDGET_NOTICE.format(step=label)) from None
            except Exception:  # noqa: BLE001 — 못 연 페이지는 건너뛴다
                continue
            if page.get("text"):
                pages[url] = page
        if not pages:
            return Enriched(Trends(), notices=[f"{label}: 연 페이지가 없어 건너뛰었습니다."])

        page_block = "\n\n".join(
            f"### URL: {u}\n{normalize_ws(p['text'])[:PAGE_CHARS_FOR_LLM]}" for u, p in pages.items())
        draft = _call(provider, "trends", "trends",
                      f"## 회사\n{company}\n\n## 공고 신호\n{sig_text}\n\n## 이번에 연 페이지\n{page_block}",
                      TrendsDraft, max_tokens=2000)
    except _Fallback as f:
        return Enriched(Trends(), notices=[f.notice])

    return _check_trends(draft, pages, signals, today)


def _check_trends(draft: TrendsDraft, pages: dict[str, dict], signals: Sequence[Signal], today: date) -> Enriched[Trends]:
    violations: list[Violation] = []
    year_ago = _months_before(today, 12)
    half_year_ago = _months_before(today, 6)
    kept: list[tuple[date, str | None, FactDraft, bool]] = []
    for i, f in enumerate(draft.facts, 1):
        ref = f.ref or f"F{i}"
        item = f"동향:{ref}"
        page = pages.get(f.url)
        if page is None:
            violations.append(Violation(rule="V2", item_id=item, reason="이번 실행에서 연 페이지가 아님"))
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
            violations.append(Violation(rule="V1", item_id=f"가설{i}", reason=reason))
            continue
        hyps.append(Hypothesis(hypothesis_id=f"H{len(hyps) + 1}", text=h.text.strip(), based_on=based))

    return Enriched(Trends(facts, hyps), used_ai=bool(facts or hyps), violations=violations)


__all__ = [
    "Enriched", "Trends", "ScoreFn", "BUDGET_NOTICE", "ERROR_NOTICE",
    "ai_name_signals", "ai_diagnose", "ai_propose", "ai_rewrite", "ai_chat", "ai_trends",
    "invented_tokens", "normalize_ws", "schema_of",
    "SignalsDraft", "DiagnosesDraft", "ProposalsDraft", "ProposalDraft", "RewritesDraft", "ChatDraft",
    "QueriesDraft", "PickDraft", "TrendsDraft",
]
