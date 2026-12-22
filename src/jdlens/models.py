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
# 신호·공통 요건의 구분 (F13, A54): 근거 문장 섹션 중 무게가 가장 큰 것. 이름은 섹션과 같다.
Tier = Literal["required", "duties", "preferred", "intro", "etc"]
SentenceClass = Literal["info", "common", "unique"]
SignalLevel = Literal["strong", "medium"]
Verdict = Literal["proven", "partial", "missing"]
ProposalKind = Literal["new", "reinforce"]
Mode = Literal["basic", "ai"]
Depth = Literal[1, 2, 3, 4, 5]  # 증거 깊이 (F14, A55). 점수가 아니라 근거의 종류다
RuleId = Literal["V1", "V2", "V3", "V4", "V5", "V6", "V7"]

SECTION_LABELS: dict[str, str] = {
    "intro": "회사·팀 소개",
    "duties": "주요 업무",
    "required": "자격 요건",
    "preferred": "우대 사항",
    "etc": "기타",
}

# 제안 완료 기준 개수 (V7). 기간(주) 대신 "최소 버전"과 "확장" 두 단계로 말한다 (DECISION A18).
MIN_MINIMUM_CRITERIA = 2
MIN_EXTENSION_CRITERIA = 1


# ---------------- F1 공고 ----------------

class Sentence(BaseModel):
    sent_id: str = Field(description="섹션-순번. 예: duties-3 (섹션 안에서 1부터)")
    section: SectionName
    text: str


class PostingMeta(BaseModel):
    """붙여넣은 페이지 전체에서 본문과 따로 떼어 둔 정보 (A34). 문장 판정·점수에는 쓰지 않는다."""

    company: str | None = None
    highlights: list[str] = Field(default_factory=list, description="회사 실적·투자·수상 줄 (원문 그대로)")
    tags: list[str] = Field(default_factory=list, description="회사·공고 태그 줄 (원문 그대로)")
    body_lines: int = 0
    dropped_lines: int = Field(default=0, description="메뉴·추천 공고·푸터로 보고 뺀 줄 수")
    masked: int = Field(default=0, description="가린 연락처·이름 수")
    trimmed_by: Literal["engine", "ai", "none"] = "none"


class Posting(BaseModel):
    source_url: str | None = None
    fetched_at: datetime | None = None
    title: str | None = None
    sentences: list[Sentence]
    meta: PostingMeta | None = None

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
    meaning: str = Field(default="", max_length=200, description="이 신호가 뜻하는 것 (한 문장)")
    action: str = Field(default="", max_length=200, description="지원자가 할 일 (한 문장)")
    tier: Tier = Field(default="etc", description="필수/업무/우대 구분. 코드가 sent_ids 섹션으로 정한다 (F13)")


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


class LineDepth(BaseModel):
    """내 자료 한 줄의 증거 깊이 (F14, A55). 코드가 단서 낱말로 정한다. 합계·평균으로 요약하지 않는다."""

    line_id: int
    level: Depth | None = Field(default=None, description="1 학습 · 2 교육 실습 · 3 독립 구현 · 4 사용자 검증 · 5 실측 성과. None = 경험 줄이 아님")
    cues: list[str] = Field(default_factory=list, description="걸린 단서 '종류:글자'. 글자는 그 줄에 실제로 있는 것만. 예: 'edu:부트캠프'")
    listing: bool = Field(default=False, description="행동·학습 단서 없이 기술 이름만 늘어놓은 줄")


class Diagnosis(BaseModel):
    signal_id: str
    verdict: Verdict
    line_ids: list[int] = Field(default_factory=list, description="근거 줄. proven·partial이면 1개 이상 (V5)")
    note: str = Field(default="", description="왜 이렇게 봤는지 (결론)")
    gap: str = Field(default="", description="보강할 점. 없으면 빈칸")
    focus: str = Field(default="", description="note에서 형광펜을 칠할 구절. note에 그대로 있는 글만 (A47)")
    judged_by: Literal["engine", "ai"] = "engine"
    depth: Depth | None = Field(default=None, description="근거 줄의 가장 깊은 증거 깊이. 코드가 채운다 (F14, V5)")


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


class HiringNote(BaseModel):
    """지원 자격·고용 형태 안내: "신입 지원 가능", "인턴 6개월 · 전환형" (A42). 걸림 조건도 신호도 아니다."""

    kind: Literal["entry", "employment"]
    label: str = Field(max_length=60)
    sent_ids: list[str] = Field(default_factory=list, description="근거 문장 ID")
    from_title: bool = Field(default=False, description="공고 제목도 근거다. 문장 ID가 없으면 반드시 True")
    action: str = Field(default="", max_length=200, description="지원자가 할 일 (한두 문장)")


class RequirementCheck(BaseModel):
    """공통 요건(자격 요건의 흔한 문장)을 내 자료가 언급하는지. 판정이 아니라 '자료에 보이는가'다."""

    sent_id: str
    item: str = Field(description="일치한 기준선 항목 이름")
    status: Literal["found", "not_found"]
    line_ids: list[int] = Field(default_factory=list)
    tier: Tier = Field(default="required", description="문장 섹션 (F13)")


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
    minimum: list[str] = Field(description="최소 버전 완료 기준 2개 이상 (V7). 여기까지면 지원서에 쓸 수 있다")
    extension: list[str] = Field(description="확장 완료 기준 1개 이상 (V7). 시간이 되면 더 하는 것")


class Rewrite(BaseModel):
    line_id: int
    after: str = Field(description="원문에 없는 사실은 [채워 넣기: …] 빈칸")
    signal_ids: list[str] = Field(default_factory=list)


# ---------------- F7 회사 동향 (AI 모드) ----------------

class Fact(BaseModel):
    """확인된 사실: 이번 실행에서(또는 같은 날 먼저) 연 페이지 본문에 인용이 실제로 있다 (A48)."""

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


# ---------------- F7 회사 알아보기 (AI 모드, A51) ----------------

class CompanyNote(BaseModel):
    """공식 사이트에서 확인한 사실 하나. 이런 페이지는 날짜가 없어 게시일 대신 확인한 날을 보인다."""

    note_id: str = Field(description="C1, C2 …")
    kind: Literal["business", "culture", "team"] = Field(description="하는 일 · 일하는 방식 · 팀")
    summary: str
    url: str
    quote: str = Field(description="페이지 원문 인용 (V2가 페이지 본문과 대조)")
    checked_on: date


class CompanyPost(BaseModel):
    """회사 블로그 글 하나. guess·question은 사실이 아니라 추론이라 화면에서 "가설"로 표시한다."""

    post_id: str = Field(description="B1, B2 …")
    title: str
    url: str
    summary: str
    problem: str = Field(default="", description="글이 다룬 문제. 문제를 푼 이야기가 아니면 세 칸 모두 빈칸")
    solution: str = Field(default="", description="푼 방법")
    result: str = Field(default="", description="달라진 점. 글에 없으면 빈칸")
    quote: str = Field(description="글 원문 인용 (V2가 글 본문과 대조)")
    published_at: date | None = Field(default=None, description="글에 날짜 표시가 없으면 None")
    checked_on: date
    signal_ids: list[str] = Field(default_factory=list, description="이 글과 이어지는 공고 신호")
    guess: str = Field(default="", description="신호와 어떻게 이어질 수 있는지 (가설)")
    question: str = Field(default="", description="면접에서 나올 만한 질문 (가설)")


class CompanyProfile(BaseModel):
    site_url: str | None = None
    blog_url: str | None = None
    careers_url: str | None = None
    notes: list[CompanyNote] = Field(default_factory=list)
    posts: list[CompanyPost] = Field(default_factory=list)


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
    want_proposals: bool = True
    want_trends: bool = False
    company: str | None = Field(default=None, description="동향 검색용 회사 이름 (없으면 공고에서 추정)")
    company_url: str | None = Field(default=None, max_length=300, description="회사 홈페이지 주소 (선택, 없으면 찾는다 — A51)")


class BriefPoint(BaseModel):
    signal_id: str
    name: str
    level: SignalLevel
    reason: str = Field(description="왜 이 공고만의 신호인지 한 줄 (근거 문장 수와 판단 이유, 점수 숫자 없음)")
    verdict: Verdict | None = Field(default=None, description="내 자료가 있으면 그 신호의 판정")
    tier: Tier = "etc"


class Brief(BaseModel):
    """첫 화면 요약 (DECISION A17·A18). 자세히 보기의 앞부분을 자른 것이 아니라 따로 쓴 문장이다."""
    headline: str = Field(description="공고 한 줄 요약 (문장)")
    points: list[BriefPoint] = Field(default_factory=list, max_length=3)
    notes: list[str] = Field(default_factory=list, description="걸림 조건·내 자료 한 문장씩")
    gate_count: int = 0
    next_action: str
    next_target: str = Field(description="자세히 볼 카드 id (예: proposals-card)")
    intros: dict[str, str] = Field(
        default_factory=dict,
        description="섹션 머리말: 지원 준비에서 막히는 점 + 이 기능이 하는 일, 결과 숫자를 넣은 문장 (A36)",
    )


class MaterialSource(BaseModel):
    """내 자료를 어디서 얼마나 읽었는지 (DECISION A24). 링크를 못 읽으면 그대로 알린다."""
    kind: Literal["text", "file", "url"]
    name: str = Field(max_length=300)
    status: Literal["read", "failed"]
    chars: int = 0
    title: str | None = Field(default=None, max_length=200)
    reason: str | None = Field(default=None, max_length=200)
    read_by: Literal["code", "ai"] = Field(default="code", description="ai: 이미지로 된 PDF를 AI가 옮겨 적음 (A44)")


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
    line_depths: list[LineDepth] = Field(default_factory=list, description="내 자료 줄마다의 증거 깊이. materials처럼 응답에만 담는다 (F14)")
    gates: list[Gate] = Field(default_factory=list, description="지원 걸림 조건 (맨 위 경고)")
    hiring: list[HiringNote] = Field(default_factory=list, description="신입 지원 가능·고용 형태 (A42)")
    requirement_checks: list[RequirementCheck] = Field(default_factory=list, description="공통 요건이 내 자료에 보이는가")
    looks_like_posting: bool = Field(default=True, description="입력이 채용공고처럼 보이는가")
    coverage: Coverage | None = None
    proposals: list[Proposal] = Field(default_factory=list)
    rewrites: list[Rewrite] = Field(default_factory=list)
    facts: list[Fact] = Field(default_factory=list)
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    company_profile: CompanyProfile | None = Field(default=None, description="공식 사이트·블로그에서 확인한 회사 정보 (A51)")
    excluded: list[Violation] = Field(default_factory=list, description="검증에 걸려 뺀 항목 ('제외 n건')")
    notices: list[str] = Field(default_factory=list, description="사용자에게 보일 안내 (폴백, 예산 초과 등)")
    usage: Usage = Field(default_factory=Usage)
    options: AnalyzeOptions = Field(default_factory=AnalyzeOptions)
    pending: list[str] = Field(
        default_factory=list, description="아직 만드는 중인 부분: signals, materials, company, trends, proposals, rewrites. 다 끝난 리포트는 비어 있다 (A46)")
    brief: Brief | None = Field(default=None, description="첫 화면 요약. 검증을 마친 결과로만 만든다")
    chat_starters: list[str] = Field(default_factory=list, description="대화창 시작 질문. 엔진이 답을 찾는 질문만 (A57)")
    material_sources: list[MaterialSource] = Field(default_factory=list, description="내 자료 읽기 상태")
    company: str | None = Field(default=None, max_length=100, description="동향 검색에 쓴 회사 이름 (직접 입력 또는 공고에서 찾음)")
