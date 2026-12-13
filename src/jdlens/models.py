"""JD-Lens 데이터 계약.

핵심 원칙 (PRD §2, DECISION A2): 공고·내 자료를 가리키는 모든 근거는 **ID 포인터**다.
인용 글자는 `Posting.text_of()` / `Materials.text_of()`로 코드가 원문에서 꺼낸다.
LLM이 만드는 모델(`ai/` 의 *Draft)에는 공고·내 자료 인용 텍스트 필드가 없다.

모든 모듈은 이 파일의 타입으로만 주고받는다. 이 파일을 바꾸면 DECISION.md에 기록한다.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

SectionName = Literal["intro", "duties", "required", "preferred", "etc"]
SentenceClass = Literal["info", "common", "unique"]
SignalLevel = Literal["strong", "medium"]
Verdict = Literal["proven", "partial", "missing"]
ProposalKind = Literal["new", "reinforce"]
Mode = Literal["basic", "ai"]
RuleId = Literal["V1", "V2", "V3", "V4", "V5", "V6", "V7"]

SECTION_LABELS: dict[str, str] = {
    "intro": "회사·팀 소개",
    "duties": "주요 업무",
    "required": "자격 요건",
    "preferred": "우대 사항",
    "etc": "기타",
}

# 준비 기간별 범위 (주당 약 15시간 가정). DECISION A1 (기획 단계 D30)을 이어받는다.
HOURS_PER_WEEK = 15
PREP_SCOPES: dict[int, str] = {
    1: "작게 끝내기: 핵심 신호 1개를 증명하는 작은 도구·스크립트 1개 + README",
    2: "동작하는 결과물: 도구 1개 + 사용 문서 + 도입 전후를 비교한 측정 1개",
    3: "완성도 높이기: 2주 범위 + 확장 1개(배포·대시보드·테스트 자동화 중) + 회고 글",
}


# ---------------- F1 공고 ----------------

class Sentence(BaseModel):
    sent_id: str = Field(description="섹션-순번. 예: duties-3 (섹션 안에서 1부터)")
    section: SectionName
    text: str


class Posting(BaseModel):
    source_url: str | None = None
    fetched_at: datetime | None = None
    title: str | None = None
    sentences: list[Sentence]

    def text_of(self, sent_id: str) -> str | None:
        for s in self.sentences:
            if s.sent_id == sent_id:
                return s.text
        return None

    def ids(self) -> set[str]:
        return {s.sent_id for s in self.sentences}


# ---------------- F2 문장 판정 ----------------

class SentenceJudgement(BaseModel):
    sent_id: str
    cls: SentenceClass
    matched_items: list[str] = Field(default_factory=list, description="일치한 기준선 항목 이름")
    specifics: list[str] = Field(
        default_factory=list,
        description="고유로 본 근거. 예: 'emphasis:가장', 'context:폐쇄망', 'tech:Kueue', 'making:도구+개발'",
    )
    reason: str = Field(description="사람이 읽는 한 줄 이유 (한국어)")


# ---------------- F3 신호 ----------------

class Signal(BaseModel):
    signal_id: str = Field(description="S1, S2 …")
    name: str
    sent_ids: list[str] = Field(min_length=1)
    score: int
    level: SignalLevel
    breakdown: dict[str, int] = Field(default_factory=dict, description="조건별 점수 (PRD §5.1)")
    named_by: Literal["engine", "ai"] = "engine"


# ---------------- F4 내 자료 ----------------

class MaterialLine(BaseModel):
    line_id: int = Field(description="1부터")
    text: str = Field(description="연락처를 가린 뒤 내용")


class Materials(BaseModel):
    lines: list[MaterialLine]
    masked_count: int = 0

    def text_of(self, line_id: int) -> str | None:
        for ln in self.lines:
            if ln.line_id == line_id:
                return ln.text
        return None


class Diagnosis(BaseModel):
    signal_id: str
    verdict: Verdict
    line_ids: list[int] = Field(default_factory=list, description="근거 줄. proven·partial이면 1개 이상 (V5)")
    note: str = ""
    judged_by: Literal["engine", "ai"] = "engine"


class Coverage(BaseModel):
    strong_total: int
    strong_proven: int
    strong_partial: int


class Gate(BaseModel):
    """지원 걸림 조건: 경력 연차·학력 등 충족 못 하면 지원 자체가 어려운 필수 조건 (검토 반영, A14)."""

    kind: Literal["experience", "education", "other"]
    label: str = Field(description="짧은 한국어 설명. 예: '실무 경력 3년 이상'")
    sent_ids: list[str] = Field(min_length=1)
    years: int | None = None


class RequirementCheck(BaseModel):
    """공통 요건(자격 요건의 흔한 문장)을 내 자료가 언급하는지. 판정이 아니라 '자료에 보이는가'다."""

    sent_id: str
    item: str = Field(description="일치한 기준선 항목 이름")
    status: Literal["found", "not_found"]
    line_ids: list[int] = Field(default_factory=list)


# ---------------- F5 포폴 제안 / F8 고쳐 쓰기 ----------------

class Proposal(BaseModel):
    proposal_id: str = Field(description="P1, P2 …")
    kind: ProposalKind
    title: str
    one_liner: str
    why: str = Field(description="왜 이 공고에: 신호·동향 근거 설명")
    signal_ids: list[str] = Field(min_length=1)
    fact_ids: list[str] = Field(default_factory=list)
    deliverables: list[str]
    weekly_plan: list[str] = Field(description="주차별 계획. 길이 = weeks (V7)")
    done_criteria: list[str] = Field(description="완료 기준 2개 이상 (V7)")
    weeks: int = Field(ge=1, le=3)


class Rewrite(BaseModel):
    line_id: int
    after: str = Field(description="원문에 없는 사실은 [채워 넣기: …] 빈칸")
    signal_ids: list[str] = Field(default_factory=list)


# ---------------- F7 회사 동향 (AI 모드) ----------------

class Fact(BaseModel):
    """확인된 사실: 이번 실행에서 연 페이지 본문에 인용이 실제로 있다."""

    fact_id: str
    summary: str
    url: str
    published_at: date
    quote: str = Field(description="외부 페이지 원문 인용 (V2가 페이지 본문과 대조)")
    stale: bool = False


class Hypothesis(BaseModel):
    hypothesis_id: str
    text: str
    based_on: list[str] = Field(default_factory=list)


# ---------------- F6 공고와 대화 ----------------

class ChatAnswer(BaseModel):
    question: str
    answer: str
    sent_ids: list[str] = Field(default_factory=list, description="근거 문장 ID")
    found: bool = Field(description="공고에 관련 내용이 있었는가")
    answered_by: Literal["engine", "ai"] = "engine"
    notices: list[str] = Field(default_factory=list, description="예산·오류 등 안내")


# ---------------- F9 검증 ----------------

class Violation(BaseModel):
    rule: RuleId
    item_id: str
    reason: str


# ---------------- F11 사용량 ----------------

class Usage(BaseModel):
    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    web_searches: int = 0
    pages_fetched: int = 0
    cost_usd: float = 0.0
    budget_usd: float = 0.0
    budget_exhausted: bool = False


# ---------------- 리포트 ----------------

class AnalyzeOptions(BaseModel):
    prep_weeks: int = Field(default=2, ge=1, le=3)
    want_proposals: bool = True
    want_trends: bool = False
    company: str | None = Field(default=None, description="동향 검색용 회사 이름 (없으면 공고에서 추정)")


class Report(BaseModel):
    mode: Mode
    generated_at: datetime
    posting: Posting
    judgements: list[SentenceJudgement]
    signals: list[Signal]
    materials: Materials | None = Field(
        default=None, description="응답에만 담아 사용자에게 돌려준다. 서버는 저장하지 않는다 (PRD §8)"
    )
    diagnoses: list[Diagnosis] = Field(default_factory=list)
    gates: list[Gate] = Field(default_factory=list, description="지원 걸림 조건 (맨 위 경고)")
    requirement_checks: list[RequirementCheck] = Field(default_factory=list, description="공통 요건이 내 자료에 보이는가")
    looks_like_posting: bool = Field(default=True, description="입력이 채용공고처럼 보이는가")
    coverage: Coverage | None = None
    proposals: list[Proposal] = Field(default_factory=list)
    rewrites: list[Rewrite] = Field(default_factory=list)
    facts: list[Fact] = Field(default_factory=list)
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    excluded: list[Violation] = Field(default_factory=list, description="검증에 걸려 뺀 항목 ('제외 n건')")
    notices: list[str] = Field(default_factory=list, description="사용자에게 보일 안내 (폴백, 예산 초과 등)")
    usage: Usage = Field(default_factory=Usage)
    options: AnalyzeOptions = Field(default_factory=AnalyzeOptions)
