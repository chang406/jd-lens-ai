"""Tool Use 루프 (PRD §7, DECISION D10~D12, D24~D26).

에이전트 루프 하나를 두 단계로 실행한다.
- 단계 A · 분석가: 기준선 비교 → 신호 점수 → 웹 검색·페이지 열람 → verify_report
- 단계 B · 진단·설계자: 진단 → 포폴 제안 → verify_report (고쳐 쓰기 F5는 P1, with_rewrites로 켠다)

LLM은 판단(신호 묶기, 검색어, 진단)만 한다. 점수와 검증은 코드가 한다.
verify_report는 결과 제출 도구다. 첫 실패는 실패 목록을 돌려주고, 두 번째 실패는 실패 항목을 지운 뒤 끝낸다.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Callable, Protocol

from pydantic import BaseModel, ValidationError

from jdlens import prompts
from jdlens.models import (
    Baseline,
    CompareInput,
    Coverage,
    FetchPageInput,
    MaterialLine,
    PageContent,
    Posting,
    Report,
    ScoreSignalsInput,
    Signal,
    StageADraft,
    StageAResult,
    StageBResult,
    ToolError,
    VerifyContext,
    VerifyOutcome,
    tool_schema,
)
from jdlens.tools.baseline import candidate_sentences, compare_with_baseline, load_baseline, score_signals
from jdlens.tools.materials import load_my_materials
from jdlens.tools.posting import build_posting, fetch_job_posting
from jdlens.tools.verify import (
    drop_failed,
    mark_stale,
    too_old,
    verify_report,
    verify_stage_a,
    verify_stage_b,
)
from jdlens.tools.web import fetch_page

DEFAULT_MODEL = "claude-sonnet-5-5"
MAX_TURNS = 15  # 단계마다. 턴 = 모델 응답 1회 (D12)
MAX_TOKENS = 16000
MAX_SUBMITS = 2  # 첫 제출 + 수정 1회 (PRD F7)
MAX_PAGE_FETCHES = 5  # 대량 수집 금지 (CLAUDE.md §6), 비용 (D29)
MIN_FACTS = 2  # 동향이 이보다 적으면 한 번 더 찾게 한다 (D34)
MAX_FETCH_ERRORS = 3  # 페이지 열기가 이만큼 실패하면 더 열지 않는다 (D29)
MAX_ERROR_TURNS = 3  # 도구가 연달아 이만큼 실패한 턴이면 단계를 멈춘다 (D29)
DEFAULT_EFFORT = "medium"  # 다단계 도구 호출의 출발점 (D29). JDLENS_EFFORT로 바꾼다
WEB_SEARCH_TOOL: dict[str, Any] = {"type": "web_search_20260318", "name": "web_search", "max_uses": 3}

# 예상 비용 계산용 단가 (USD / 100만 토큰: 입력, 출력, 캐시 읽기). 캐시 쓰기 = 입력 × 1.25, 웹 검색 = 1회 $0.01
PRICES: dict[str, tuple[float, float, float]] = {
    "claude-sonnet-5-5": (2.0, 10.0, 0.10),
    "claude-opus-5-5": (4.0, 20.0, 0.20),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
}
WEB_SEARCH_PRICE = 0.01

PageFetcher = Callable[[str], "PageContent | ToolError"]


# ---------- 이벤트 (화면의 도구 호출 로그) ----------

@dataclass
class AgentEvent:
    stage: str  # "준비" | "A" | "B"
    kind: str  # tool_call | tool_result | web_search | verify | note | error
    name: str
    detail: str = ""


EventHandler = Callable[[AgentEvent], None]


class MessagesAPI(Protocol):
    """anthropic.Anthropic().messages 와 같은 모양. 테스트는 고정 응답을 돌려주는 가짜를 넘긴다."""

    def create(self, **kwargs: Any) -> Any: ...


def default_messages_api() -> MessagesAPI:
    import anthropic  # 테스트가 SDK 없이도 돌도록 늦게 가져온다

    return anthropic.Anthropic().messages


def default_model() -> str:
    return os.environ.get("JDLENS_MODEL") or DEFAULT_MODEL


def default_effort() -> str:
    return os.environ.get("JDLENS_EFFORT") or DEFAULT_EFFORT


# ---------- 사용량 (비용 확인) ----------

@dataclass
class Usage:
    requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    web_searches: int = 0

    def add(self, usage: Any) -> None:
        self.requests += 1
        if usage is None:
            return
        self.input_tokens += getattr(usage, "input_tokens", 0) or 0
        self.output_tokens += getattr(usage, "output_tokens", 0) or 0
        self.cache_read_tokens += getattr(usage, "cache_read_input_tokens", 0) or 0
        self.cache_write_tokens += getattr(usage, "cache_creation_input_tokens", 0) or 0
        server = getattr(usage, "server_tool_use", None)
        self.web_searches += (getattr(server, "web_search_requests", 0) or 0) if server else 0

    def cost_usd(self, model: str) -> float | None:
        """예상 비용. 단가를 모르는 모델이면 None."""
        if model not in PRICES:
            return None
        price_in, price_out, price_read = PRICES[model]
        tokens = (self.input_tokens * price_in + self.output_tokens * price_out
                  + self.cache_read_tokens * price_read + self.cache_write_tokens * price_in * 1.25)
        return tokens / 1_000_000 + self.web_searches * WEB_SEARCH_PRICE

    def summary(self, model: str) -> str:
        cost = self.cost_usd(model)
        price = f" · 예상 비용 약 ${cost:.2f}" if cost is not None else ""
        return (f"요청 {self.requests}회 · 입력 {self.input_tokens:,} (캐시 읽기 {self.cache_read_tokens:,}, "
                f"캐시 쓰기 {self.cache_write_tokens:,}) · 출력 {self.output_tokens:,} 토큰 · "
                f"웹 검색 {self.web_searches}회{price}")


# ---------- 도구 결과 ----------

@dataclass
class ToolOutcome:
    content: str
    is_error: bool = False


def _dump(value: Any) -> str:
    if isinstance(value, BaseModel):
        return value.model_dump_json()
    if isinstance(value, list):
        return json.dumps([v.model_dump(mode="json") if isinstance(v, BaseModel) else v for v in value],
                          ensure_ascii=False)
    return json.dumps(value, ensure_ascii=False, default=str)


def _error(message: str) -> ToolOutcome:
    return ToolOutcome(json.dumps({"error": message}, ensure_ascii=False), is_error=True)


def _short(text: str, limit: int = 120) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


# ---------- 단계 공통 ----------

class Stage:
    """단계 하나: 도구 세트, 프롬프트, 도구 실행, 제출 처리."""

    name = ""
    draft_model: type[BaseModel] = BaseModel
    verify_description = ""

    def __init__(self) -> None:
        self.done = False
        self.submits = 0
        self.excluded = 0
        self.last_failed: tuple[Any, VerifyOutcome] | None = None
        self.notes: list[str] = []  # 코드가 바꾼 것을 모델에 알린다 (예: 오래된 동향 제외)
        self.prechecked = False  # 제출 전 확인은 한 번만 돌려준다 (D33)
        self.handlers: dict[str, Callable[[dict[str, Any]], ToolOutcome]] = {"verify_report": self._submit}

    # 하위 클래스가 채운다
    system_prompt = ""

    def user_prompt(self) -> str:
        raise NotImplementedError

    def tools(self) -> list[dict[str, Any]]:
        return [tool_schema("verify_report", self.verify_description, self.draft_model)]

    def precheck(self, draft: Any) -> list[str]:
        """제출을 검증하기 전에 한 번만 돌려줄 보완 요청. 기본은 없음."""
        return []

    def build(self, draft: Any) -> Any | ToolError:
        raise NotImplementedError

    def verify(self, result: Any) -> VerifyOutcome:
        raise NotImplementedError

    def accept(self, result: Any) -> None:
        raise NotImplementedError

    # 실행
    def handle(self, name: str, raw: dict[str, Any]) -> ToolOutcome:
        handler = self.handlers.get(name)
        if handler is None:
            return _error(f"알 수 없는 도구입니다: {name}")
        return handler(raw)

    def _submit(self, raw: dict[str, Any]) -> ToolOutcome:
        try:
            draft = self.draft_model.model_validate(raw)
        except ValidationError as exc:
            return _error(f"제출 형식이 맞지 않습니다: {exc.errors(include_url=False)[:5]}")
        problems = [] if self.prechecked else self.precheck(draft)
        if problems:  # 검증 실패가 아니라 빠진 것을 한 번 알려 준다. 제출 횟수에 넣지 않는다
            self.prechecked = True
            return ToolOutcome(_dump({
                "passed": False,
                "precheck": problems,
                "message": "검증 전에 빠진 것이 있습니다. 보완해서 초안 전체를 다시 제출하세요. 이 안내는 한 번만 합니다.",
            }))
        result = self.build(draft)
        if isinstance(result, ToolError):
            return _error(result.error)
        outcome = self.verify(result)
        self.submits += 1
        notes, self.notes = self.notes, []
        if outcome.passed:
            self.accept(result)
            return ToolOutcome(_dump({"passed": True, "message": "검증을 통과했습니다. 단계를 마칩니다.", "notes": notes}))
        if self.submits < MAX_SUBMITS:
            self.last_failed = (result, outcome)
            failed = [r.model_dump() for r in outcome.results if r.status == "fail"]
            return ToolOutcome(_dump({
                "passed": False,
                "failed": failed,
                "message": "실패한 항목만 고쳐서 초안 전체를 다시 제출하세요. 마지막 수정 기회입니다. 고칠 수 없으면 그 항목을 빼세요.",
                "notes": notes,
            }))
        self._drop_and_accept(result, outcome)
        return ToolOutcome(_dump({"passed": False, "message": f"실패한 {self.excluded}건을 제외하고 단계를 마칩니다."}))

    def _drop_and_accept(self, result: Any, outcome: VerifyOutcome) -> None:
        kept, removed = drop_failed(result, outcome)
        self.excluded += removed
        self.accept(kept)

    def finish_on_limit(self) -> None:
        """턴 한도에 닿았을 때: 실패한 제출이 있으면 실패 항목을 빼고 끝낸다."""
        if not self.done and self.last_failed:
            self._drop_and_accept(*self.last_failed)


# ---------- 단계 A ----------

class StageA(Stage):
    name = "A"
    draft_model = StageADraft
    system_prompt = prompts.STAGE_A_SYSTEM
    verify_description = (
        "단계 A 결과(신호·회사 동향·가설)를 제출한다. 코드가 점수를 붙이고 V1~V4를 검사해 "
        "{passed, failed[]}를 돌려준다. 수정 제출은 한 번만 할 수 있다."
    )

    def __init__(
        self, posting: Posting, baseline: Baseline, today: date, fetcher: PageFetcher, with_trends: bool = True
    ) -> None:
        super().__init__()
        self.with_trends = with_trends
        self.system_prompt = prompts.stage_a_system(with_trends)
        self.fetch_errors = 0
        self.posting = posting
        self.baseline = baseline
        self.today = today
        self.fetcher = fetcher
        self.fetches = 0
        self.by_id = {s.sent_id: s for s in posting.sentences}
        matches = compare_with_baseline(posting.sentences, baseline)
        self.common_ids = {m.sent_id for m in matches if m.common}
        self.candidates = candidate_sentences(posting, baseline, self.common_ids)
        self.ctx = VerifyContext(posting_text=posting.text, common_sent_ids=self.common_ids, today=today)
        self.result: StageAResult | None = None
        self.handlers.update({
            "compare_with_baseline": self._compare,
            "score_signals": self._score,
            "fetch_page": self._fetch_page,
        })

    def user_prompt(self) -> str:
        return prompts.stage_a_user(self.posting, self.baseline, self.today.isoformat(), self.candidates)

    def precheck(self, draft: StageADraft) -> list[str]:
        """후보 문장을 빠뜨리지 않았는지, 동향이 너무 적지 않은지 (D33, D34)."""
        problems = []
        covered = {sid for s in draft.signals for sid in s.sent_ids} | {s.sent_id for s in draft.skipped}
        missing = [c.sent_id for c in self.candidates if c.must_cover and c.sent_id not in covered]
        if missing:
            problems.append(f"[반드시 다룸] 후보 {missing}을 어느 신호에도 넣지 않았고 skipped에도 없습니다. "
                            "신호에 묶거나 skipped에 이유를 적으세요.")
        if self.with_trends and len(draft.facts) < MIN_FACTS and self.fetches < MAX_PAGE_FETCHES:
            problems.append(f"동향이 {len(draft.facts)}건입니다. 아직 검색·열람 여유가 있으면 다른 주제(제품·고객·기술)로 "
                            f"{MIN_FACTS - len(draft.facts)}건 이상 더 찾아 보세요. 못 찾으면 그대로 다시 제출해도 됩니다.")
        return problems

    def tools(self) -> list[dict[str, Any]]:
        return [
            tool_schema("compare_with_baseline",
                        "공고 문장 ID를 받아 직무 기준선과 같은 공통 문장인지 돌려준다.", CompareInput),
            tool_schema("score_signals",
                        "신호 후보(문장 묶음)의 강도를 코드 규칙으로 계산한다. 2점 이하는 level=null(제외).",
                        ScoreSignalsInput),
            *self._trend_tools(),
            *super().tools(),
        ]

    def _trend_tools(self) -> list[dict[str, Any]]:
        if not self.with_trends:  # 동향을 고르지 않으면 검색 도구를 주지 않는다 (D31)
            return []
        return [
            WEB_SEARCH_TOOL,
            tool_schema("fetch_page",
                        "URL 1건의 본문 앞부분(최대 6,000자)과 게시일(published_at)을 가져온다. 인용은 이 본문에서만 한다.",
                        FetchPageInput),
        ]

    def _compare(self, raw: dict[str, Any]) -> ToolOutcome:
        try:
            ids = CompareInput.model_validate(raw).sent_ids
        except ValidationError as exc:
            return _error(f"입력이 맞지 않습니다: {exc.errors(include_url=False)[:3]}")
        unknown = [sid for sid in ids if sid not in self.by_id]
        if unknown:
            return _error(f"공고에 없는 문장 ID: {unknown}")
        return ToolOutcome(_dump(compare_with_baseline([self.by_id[sid] for sid in ids], self.baseline)))

    def _score(self, raw: dict[str, Any]) -> ToolOutcome:
        try:
            candidates = ScoreSignalsInput.model_validate(raw).candidates
        except ValidationError as exc:
            return _error(f"입력이 맞지 않습니다: {exc.errors(include_url=False)[:3]}")
        scores = score_signals(candidates, self.posting, self.baseline)
        return _error(scores.error) if isinstance(scores, ToolError) else ToolOutcome(_dump(scores))

    def _fetch_page(self, raw: dict[str, Any]) -> ToolOutcome:
        try:
            url = FetchPageInput.model_validate(raw).url
        except ValidationError as exc:
            return _error(f"입력이 맞지 않습니다: {exc.errors(include_url=False)[:3]}")
        if self.fetches >= MAX_PAGE_FETCHES:
            return _error(f"fetch_page는 한 번 실행에 최대 {MAX_PAGE_FETCHES}번입니다. 지금 있는 자료로 제출하세요.")
        if self.fetch_errors >= MAX_FETCH_ERRORS:
            return _error(f"페이지 열기가 {MAX_FETCH_ERRORS}번 실패해 더 열지 않습니다. 지금 있는 자료로 제출하세요.")
        self.fetches += 1
        page = self.fetcher(url)
        if isinstance(page, ToolError):
            self.fetch_errors += 1
            return _error(page.error)
        self.ctx.pages[page.url] = page
        return ToolOutcome(_dump(page))

    def build(self, draft: StageADraft) -> StageAResult | ToolError:
        """점수·강도는 코드가 붙이고, 2점 이하 신호는 뺀다 (PRD §5.1)."""
        scores = score_signals(draft.signals, self.posting, self.baseline)
        if isinstance(scores, ToolError):
            return scores
        signals = [
            Signal(**candidate.model_dump(), score=score.score, level=score.level, breakdown=score.breakdown)
            for candidate, score in zip(draft.signals, scores)
            if score.level is not None
        ]
        common = [s.text for s in self.posting.sentences if s.sent_id in self.common_ids]
        facts = draft.facts if self.with_trends else []
        old = [f.fact_id for f in facts if too_old(f, self.today)]
        if old:
            self.notes.append(f"12개월이 지난 동향 {old}은 코드가 뺐습니다 (D28).")
        recent = sorted((f for f in facts if f.fact_id not in old),
                        key=lambda f: f.published_at or date.min, reverse=True)  # 새 소식부터
        return StageAResult(
            common=common,
            signals=signals,
            facts=mark_stale(recent, self.today),
            hypotheses=draft.hypotheses,
        )

    def verify(self, result: StageAResult) -> VerifyOutcome:
        return verify_stage_a(result, self.ctx)

    def accept(self, result: StageAResult) -> None:
        self.result = result
        self.done = True


# ---------- 단계 B ----------

class StageB(Stage):
    name = "B"
    draft_model = StageBResult
    system_prompt = prompts.STAGE_B_SYSTEM
    verify_description = (
        "단계 B 결과(진단·고쳐 쓰기·포폴 제안)를 제출한다. 코드가 V5~V7을 검사해 "
        "{passed, failed[]}를 돌려준다. 수정 제출은 한 번만 할 수 있다."
    )

    def __init__(
        self,
        stage_a: StageAResult,
        materials: list[MaterialLine],
        ctx: VerifyContext,
        with_rewrites: bool = False,
        with_proposals: bool = True,
    ) -> None:
        super().__init__()
        self.with_rewrites = with_rewrites
        self.with_proposals = with_proposals
        self.system_prompt = prompts.stage_b_system(with_rewrites, with_proposals)
        self.stage_a = stage_a
        self.materials = materials
        self.ctx = ctx
        self.result: StageBResult | None = None

    def user_prompt(self) -> str:
        return prompts.stage_b_user(self.stage_a, self.ctx.prep_weeks, self.materials)

    def build(self, draft: StageBResult) -> StageBResult:
        update: dict[str, list] = {}
        if not self.materials:  # 자료가 없으면 진단·고쳐 쓰기는 없다 (F4)
            update = {"diagnoses": [], "rewrites": []}
        elif not self.with_rewrites:  # F5는 P1 (D23)
            update = {"rewrites": []}
        if not self.with_proposals:  # 사용자가 제안을 고르지 않았다 (D31)
            update["proposals"] = []
        return draft.model_copy(update=update) if update else draft

    def verify(self, result: StageBResult) -> VerifyOutcome:
        return verify_stage_b(result, self.stage_a.signals, self.ctx, {f.fact_id for f in self.stage_a.facts})

    def accept(self, result: StageBResult) -> None:
        self.result = result
        self.done = True


# ---------- 루프 ----------

def _block_type(block: Any) -> str:
    return getattr(block, "type", None) or (block.get("type") if isinstance(block, dict) else "")


def _container_id(response: Any) -> str | None:
    container = getattr(response, "container", None)
    return getattr(container, "id", None) if container else None


def run_stage(
    stage: Stage,
    api: MessagesAPI,
    model: str,
    emit: EventHandler,
    max_turns: int = MAX_TURNS,
    usage: Usage | None = None,
    effort: str | None = None,
) -> bool:
    """도구 호출 루프. 단계가 verify_report로 끝나면 True."""
    messages: list[dict[str, Any]] = [{"role": "user", "content": stage.user_prompt()}]
    tools = stage.tools()
    container: str | None = None
    nudged = False
    error_turns = 0
    for _turn in range(max_turns):
        request: dict[str, Any] = dict(
            model=model, max_tokens=MAX_TOKENS, system=stage.system_prompt, tools=tools, messages=messages,
            cache_control={"type": "ephemeral"},  # 턴마다 늘어나는 대화 앞부분을 캐시한다 (D29)
            output_config={"effort": effort or default_effort()},
        )
        if container:
            request["container"] = container
        response = api.create(**request)
        if usage is not None:
            usage.add(getattr(response, "usage", None))
        container = _container_id(response) or container
        messages.append({"role": "assistant", "content": response.content})
        for block in response.content:
            if _block_type(block) == "server_tool_use":
                emit(AgentEvent(stage.name, "web_search", block.name, _short(json.dumps(block.input, ensure_ascii=False))))

        if response.stop_reason == "pause_turn":  # 서버 도구(웹 검색)가 이어서 진행한다
            continue
        if response.stop_reason == "refusal":
            emit(AgentEvent(stage.name, "error", "refusal", "모델이 요청을 거절했습니다"))
            return False

        tool_uses = [b for b in response.content if _block_type(b) == "tool_use"]
        if not tool_uses:
            if nudged:
                emit(AgentEvent(stage.name, "error", "no_submit", "결과를 제출하지 않고 끝났습니다"))
                return False
            nudged = True
            messages.append({"role": "user", "content": prompts.NUDGE})
            continue

        results = []
        for block in tool_uses:
            emit(AgentEvent(stage.name, "tool_call", block.name, _short(json.dumps(block.input, ensure_ascii=False))))
            outcome = stage.handle(block.name, block.input if isinstance(block.input, dict) else {})
            kind = "verify" if block.name == "verify_report" else "tool_result"
            emit(AgentEvent(stage.name, "error" if outcome.is_error else kind, block.name, _short(outcome.content)))
            results.append({
                "type": "tool_result", "tool_use_id": block.id, "content": outcome.content, "is_error": outcome.is_error,
            })
        if stage.done:
            return True
        messages.append({"role": "user", "content": results})
        error_turns = error_turns + 1 if all(r["is_error"] for r in results) else 0
        if error_turns >= MAX_ERROR_TURNS:  # 같은 실패를 되풀이하며 비용을 쓰지 않는다 (D29)
            stage.finish_on_limit()
            emit(AgentEvent(stage.name, "error", "repeated_errors",
                            f"도구 오류가 {MAX_ERROR_TURNS}턴 연속 났습니다. 잠시 뒤 다시 시도해 주세요"))
            return stage.done

    stage.finish_on_limit()
    emit(AgentEvent(stage.name, "error" if not stage.done else "note", "turn_limit",
                    f"{max_turns}턴 한도에 닿았습니다"))
    return stage.done


# ---------- 전체 실행 ----------

@dataclass
class AgentRun:
    report: Report | None
    events: list[AgentEvent] = field(default_factory=list)
    error: str | None = None
    usage: Usage = field(default_factory=Usage)
    model: str = ""


def prepare_posting(url: str | None = None, text: str | None = None, **fetch_kwargs: Any) -> Posting | ToolError:
    """F1: 붙여넣은 텍스트가 있으면 그것을, 없으면 URL 1건을 가져온다 (DECISION D25).

    실패하면 ToolError를 돌려주고, 화면은 붙여넣기 칸을 연다.
    """
    if text and text.strip():
        return build_posting(text, url, datetime.now(timezone.utc))
    if url:
        return fetch_job_posting(url, **fetch_kwargs)
    return ToolError(error="공고 URL 또는 공고 텍스트가 필요합니다")


def _coverage(stage_a: StageAResult, stage_b: StageBResult, has_materials: bool) -> Coverage | None:
    if not has_materials:
        return None
    strong = {s.signal_id for s in stage_a.signals if s.level == "strong"}
    proven = {d.signal_id for d in stage_b.diagnoses if d.verdict == "proven"} & strong
    return Coverage(strong_total=len(strong), proven=len(proven))


def run_agent(
    posting: Posting,
    *,
    prep_weeks: int,
    materials_text: str | None = None,
    api: MessagesAPI | None = None,
    model: str | None = None,
    today: date | None = None,
    baseline: Baseline | None = None,
    page_fetcher: PageFetcher = fetch_page,
    on_event: EventHandler | None = None,
    with_rewrites: bool = False,
    include_trends: bool = True,
    include_proposals: bool = True,
) -> AgentRun:
    """공고 → 단계 A → (검증된 A 결과만) 단계 B → 리포트.

    include_trends=False면 웹 검색을 하지 않고, 자료도 제안도 없으면 단계 B를 건너뛴다 (D31).
    """
    events: list[AgentEvent] = []
    usage = Usage()

    def emit(event: AgentEvent) -> None:
        events.append(event)
        if on_event:
            on_event(event)

    api = api or default_messages_api()
    model = model or default_model()
    today = today or date.today()
    baseline = baseline or load_baseline()

    def finish(report: Report | None, error: str | None) -> AgentRun:
        emit(AgentEvent("완료", "note", "usage", usage.summary(model)))
        return AgentRun(report, events, error, usage, model)

    materials: list[MaterialLine] = []
    if materials_text and materials_text.strip():
        loaded = load_my_materials(materials_text)  # 연락처를 가린다. 저장하지 않는다 (D15)
        if isinstance(loaded, ToolError):
            return AgentRun(None, events, loaded.error, usage, model)
        materials = loaded
        emit(AgentEvent("준비", "tool_result", "load_my_materials", f"{len(materials)}줄, 연락처 가림"))

    stage_a = StageA(posting, baseline, today, page_fetcher, include_trends)
    if not run_stage(stage_a, api, model, emit, usage=usage) or stage_a.result is None:
        return finish(None, "단계 A(분석)를 끝내지 못했습니다. 잠시 뒤 다시 분석해 주세요.")

    ctx = stage_a.ctx.model_copy(update={"materials": materials, "prep_weeks": prep_weeks})
    b_result, b_ok, b_excluded = StageBResult(), True, 0
    if materials or include_proposals:
        stage_b = StageB(stage_a.result, materials, ctx, with_rewrites, include_proposals)
        b_ok = run_stage(stage_b, api, model, emit, usage=usage) and stage_b.result is not None
        b_result, b_excluded = stage_b.result or StageBResult(), stage_b.excluded

    report = Report(
        **stage_a.result.model_dump(),
        **b_result.model_dump(),
        posting_url=posting.url,
        fetched_at=posting.fetched_at,
        as_of=today,
        prep_weeks=prep_weeks,
        coverage=_coverage(stage_a.result, b_result, bool(materials)),
        excluded_count=stage_a.excluded + b_excluded,
        include_trends=include_trends,
        include_proposals=include_proposals,
    )
    final = verify_report(report, ctx)  # 화면에 "확인됨"으로 보이기 전 마지막 확인 (CLAUDE.md §3)
    report.verified = final.passed and b_ok
    emit(AgentEvent("완료", "verify", "verify_report", "최종 검증 통과" if final.passed else "최종 검증 실패"))
    return finish(report, None if b_ok else "단계 B(진단·제안)를 끝내지 못했습니다. 잠시 뒤 다시 분석해 주세요.")
