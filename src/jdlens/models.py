"""JD Lens 데이터 모델.

도구 입출력과 리포트는 모두 여기서 정의한다 (CLAUDE.md §3 스키마 우선).
확인된 사실(Fact)과 추론(Hypothesis)은 서로 다른 모델이다.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

SectionName = Literal["intro", "duties", "required", "preferred", "etc"]
SignalLevel = Literal["strong", "medium"]
Verdict = Literal["proven", "partial", "missing"]
ProposalKind = Literal["new", "reinforce"]

# 준비 기간이 결과에 주는 영향 (DECISION D30). 주당 시간은 제안의 규모를 정하는 가정이다.
HOURS_PER_WEEK = 15
PREP_SCOPES: dict[int, str] = {
    1: "작게 끝내기: 핵심 신호 1개를 증명하는 작은 도구·스크립트 1개 + README",
    2: "동작하는 결과물: 도구 1개 + 사용 문서 + 도입 전후를 비교한 측정 1개",
    3: "완성도 높이기: 2주 범위 + 확장 1개(배포·대시보드·테스트 자동화 중) + 회고 글",
}
RuleId = Literal["V1", "V2", "V3", "V4", "V5", "V6", "V7"]

SECTION_LABELS: dict[str, str] = {
    "intro": "회사·팀 소개",
    "duties": "주요 업무",
    "required": "필수",
    "preferred": "우대",
    "etc": "기타",
}


class ToolError(BaseModel):
    """도구 실패. 예외 대신 이 값을 돌려준다."""

    error: str


# ---------- F1 공고 ----------

class Sentence(BaseModel):
    sent_id: str = Field(description="섹션-순번. 예: duties-3")
    section: SectionName
    text: str


class Posting(BaseModel):
    url: str | None = Field(default=None, description="붙여넣기 입력이면 None")
    fetched_at: datetime
    text: str = Field(description="인용 대조(V1)에 쓰는 공고 본문 전체")
    sentences: list[Sentence]


class FetchJobPostingInput(BaseModel):
    url: str = Field(description="사용자가 준 채용공고 URL 1건")


# ---------- F2 신호 ----------

class CompareInput(BaseModel):
    sent_ids: list[str] = Field(description="기준선과 비교할 공고 문장 ID")


class BaselineMatch(BaseModel):
    sent_id: str
    common: bool
    matched_item: str | None = Field(default=None, description="일치한 기준선 항목")


class SignalCandidate(BaseModel):
    signal_id: str = Field(description="예: S1")
    name: str = Field(description="LLM이 붙인 신호 이름")
    sent_ids: list[str] = Field(min_length=1, description="이 신호로 묶은 문장 ID")
    quote: str = Field(description="공고 원문에서 글자 그대로 복사한 인용")


class ScoreSignalsInput(BaseModel):
    candidates: list[SignalCandidate]


class SignalScore(BaseModel):
    signal_id: str
    score: int
    level: SignalLevel | None = Field(description="2점 이하면 None (제외)")
    breakdown: dict[str, int] = Field(description="조건별 점수")


class Signal(SignalCandidate):
    """점수가 붙은 '이 공고만의 신호'. 점수는 코드가 계산한다."""

    score: int
    level: SignalLevel
    breakdown: dict[str, int] = Field(default_factory=dict)


# ---------- F3 회사 동향 ----------

class FetchPageInput(BaseModel):
    url: str


class PageContent(BaseModel):
    url: str
    text: str = Field(description="본문 앞부분 최대 6,000자")
    published_at: date | None = None
    fetched_at: datetime


class Fact(BaseModel):
    """확인된 사실: fetch_page로 연 페이지에 인용이 실제로 있는 동향."""

    fact_id: str = Field(description="예: T1")
    summary: str = Field(description="한국어 한 줄 요약")
    url: str
    published_at: date | None = Field(default=None, description="fetch_page가 돌려준 날짜")
    quote: str = Field(description="페이지 본문에서 원문 언어 그대로 복사한 인용")
    stale: bool = Field(default=False, description="12개월 초과 (코드가 설정)")


class Hypothesis(BaseModel):
    """추론. 화면에서 항상 '가설' 라벨을 단다."""

    hypothesis_id: str = Field(description="예: H1")
    text: str
    based_on: list[str] = Field(default_factory=list, description="근거로 삼은 신호·사실 ID")


# ---------- F4~F6 진단·고쳐 쓰기·제안 ----------

class LoadMaterialsInput(BaseModel):
    text: str


class MaterialLine(BaseModel):
    line_id: int
    text: str = Field(description="연락처를 가린 뒤의 내용")


class Evidence(BaseModel):
    line_id: int
    quote: str = Field(description="그 줄에서 글자 그대로 복사한 인용")


class Diagnosis(BaseModel):
    signal_id: str
    verdict: Verdict
    evidence: list[Evidence] = Field(default_factory=list, description="proven·partial이면 1개 이상")
    comment: str = ""


class Rewrite(BaseModel):
    rewrite_id: str = Field(description="예: R1")
    line_id: int
    signal_id: str
    before: str
    after: str = Field(description="원문에 없는 사실은 [채워 넣기: …]로만 쓴다")


class Proposal(BaseModel):
    proposal_id: str = Field(description="예: P1")
    kind: ProposalKind
    name: str
    summary: str
    signal_ids: list[str]
    fact_ids: list[str] = Field(default_factory=list, description="연결한 회사 동향 ID (있으면)")
    why_this_company: str = Field(default="", description="이 회사에 먹히는 이유: 신호·동향을 짚어 1~2문장")
    deliverables: list[str] = Field(description="만들 것")
    done_criteria: list[str] = Field(description="완료 기준 (2개 이상, 확인할 수 있게)")
    weekly_plan: list[str] = Field(default_factory=list, description="주차별 할 일. 개수 = weeks")
    weeks: int = Field(ge=1)


class Coverage(BaseModel):
    """진단 요약. 점수·합격 확률 대신 이것만 보여준다."""

    strong_total: int
    proven: int


# ---------- F7 검증 ----------

class VerifyResult(BaseModel):
    item_id: str
    rule: RuleId
    status: Literal["pass", "fail"]
    reason: str = ""


class VerifyOutcome(BaseModel):
    passed: bool
    results: list[VerifyResult]


class VerifyContext(BaseModel):
    """검증에 필요한 원문. 루프가 모아서 verify_report에 넘긴다 (LLM이 주지 않는다)."""

    posting_text: str
    pages: dict[str, PageContent] = Field(default_factory=dict, description="URL → fetch_page 결과")
    materials: list[MaterialLine] = Field(default_factory=list)
    common_sent_ids: set[str] = Field(default_factory=set, description="기준선과 일치한 문장")
    prep_weeks: int = 2
    today: date


# ---------- 리포트 ----------

class StageAResult(BaseModel):
    """단계 A(분석가) 출력. 검증을 통과한 것만 단계 B에 들어간다."""

    common: list[str] = Field(default_factory=list, description="공통 요구 문장")
    signals: list[Signal] = Field(default_factory=list)
    facts: list[Fact] = Field(default_factory=list)
    hypotheses: list[Hypothesis] = Field(default_factory=list)


class CandidateSentence(BaseModel):
    """코드가 고른 신호 후보 문장 (DECISION D33). 점수는 문장 하나만 봤을 때의 §5.1 점수."""

    sent_id: str
    score: int
    reasons: list[str] = Field(default_factory=list)
    similar: list[str] = Field(default_factory=list, description="다른 섹션에서 같은 말을 하는 문장 ID")
    must_cover: bool = Field(default=False, description="신호에 넣거나 skipped에 이유를 적어야 한다")


class SkippedSentence(BaseModel):
    sent_id: str
    reason: str = Field(description="신호로 쓰지 않은 이유 (예: 회사 소개일 뿐)")


class StageADraft(BaseModel):
    """단계 A가 verify_report로 제출하는 초안.

    점수·강도·공통 문장·'오래됨' 표시는 LLM이 아니라 코드가 채운다 (DECISION D4, D24).
    """

    signals: list[SignalCandidate] = Field(default_factory=list, description="이 공고만의 신호 3~5개")
    facts: list[Fact] = Field(default_factory=list, description="fetch_page로 연 페이지의 회사 동향")
    hypotheses: list[Hypothesis] = Field(default_factory=list, description="추론. 근거 ID를 단다")
    skipped: list[SkippedSentence] = Field(
        default_factory=list, description="must_cover 후보 중 신호로 쓰지 않은 문장과 이유"
    )


class StageBResult(BaseModel):
    """단계 B(진단·설계자) 출력."""

    diagnoses: list[Diagnosis] = Field(default_factory=list)
    rewrites: list[Rewrite] = Field(default_factory=list)
    proposals: list[Proposal] = Field(default_factory=list)


class Report(StageAResult, StageBResult):
    posting_url: str | None = None
    fetched_at: datetime
    as_of: date = Field(description="기준일")
    prep_weeks: int
    coverage: Coverage | None = None
    excluded_count: int = Field(default=0, description="검증 실패로 제외한 항목 수")
    verified: bool = Field(default=False, description="verify_report 통과 여부")
    include_trends: bool = Field(default=True, description="사용자가 회사 동향을 골랐는지 (D31)")
    include_proposals: bool = Field(default=True, description="사용자가 포폴 제안을 골랐는지 (D31)")


def tool_schema(name: str, description: str, model: type[BaseModel]) -> dict[str, Any]:
    """Pydantic 모델에서 Claude Tool Use용 도구 정의를 만든다."""
    return {
        "name": name,
        "description": description,
        "input_schema": model.model_json_schema(),
    }


# ---------- 기준선 ----------

class BaselineItem(BaseModel):
    item: str
    keywords: list[str]


class Baseline(BaseModel):
    role: str
    emphasis_words: list[str]
    deliverable_words: list[str]
    making_words: list[str] = Field(default_factory=list, description="산출물을 '만드는' 동사 (D18)")
    context_words: list[str] = Field(default_factory=list, description="회사 환경·제약 표지어 (D18)")
    common_items: list[BaselineItem]
