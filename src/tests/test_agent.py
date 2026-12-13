"""에이전트 루프 테스트. 실제 API 대신 고정된 모델 응답(가짜 MessagesAPI)으로 돈다."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

import pytest

from conftest import NEWS_URL, NOW, TODAY
from jdlens import agent as agent_module
from jdlens.agent import MAX_FETCH_ERRORS, MAX_TURNS, prepare_posting, run_agent
from jdlens.models import PageContent, ToolError

PAGE_TEXT = (
    "한빛AI는 시리즈 B 투자를 유치하고 추론 플랫폼 인력을 두 배로 늘린다고 밝혔다. "
    "회사는 이 페이지에만 있는 문장으로 내부 일정도 공개했다."
)
GOOD_QUOTE = "자동화 스크립트로 만들어 표준화한 뒤 제품 개선으로 연결"
MATERIALS = "홍길동 010-1234-5678 hong@example.com\n사내 GPU 서버 4대 운영, 배포 스크립트 작성\n장애 발생 시 수동으로 재시작하던 작업을 Python으로 자동화"


# ---------- 가짜 응답 ----------

@dataclass
class Block:
    type: str
    id: str | None = None
    name: str | None = None
    input: dict[str, Any] | None = None
    text: str | None = None


@dataclass
class Container:
    id: str


@dataclass
class ServerUse:
    web_search_requests: int = 0


@dataclass
class Usage:
    input_tokens: int = 1000
    output_tokens: int = 100
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    server_tool_use: ServerUse | None = None


@dataclass
class Response:
    content: list[Block]
    stop_reason: str = "tool_use"
    container: Container | None = None
    usage: Usage = field(default_factory=Usage)


@dataclass
class FakeAPI:
    script: list[Response]
    calls: list[dict[str, Any]] = field(default_factory=list)

    def create(self, **kwargs: Any) -> Response:
        self.calls.append({**kwargs, "messages": list(kwargs["messages"])})
        if not self.script:
            raise AssertionError("스크립트에 남은 응답이 없습니다")
        return self.script.pop(0)


_counter = iter(range(1000))


@pytest.fixture(autouse=True)
def no_fact_minimum(monkeypatch):
    """대부분의 테스트는 동향 1건으로 흐름만 본다. 최소 건수 확인은 따로 테스트한다."""
    monkeypatch.setattr(agent_module, "MIN_FACTS", 0)


def tool(name: str, **tool_input: Any) -> Block:
    return Block(type="tool_use", id=f"toolu_{next(_counter)}", name=name, input=tool_input)


def say(*blocks: Block, stop: str = "tool_use", container: str | None = None) -> Response:
    return Response(list(blocks), stop, Container(container) if container else None)


def fake_fetcher(url: str) -> PageContent | ToolError:
    if url != NEWS_URL:
        return ToolError(error="HTTP 404")
    return PageContent(url=url, text=PAGE_TEXT, published_at=date(2026, 10, 1), fetched_at=NOW)


def signal(quote: str = GOOD_QUOTE, **changes: Any) -> dict[str, Any]:
    base = {"signal_id": "S1", "name": "해결→자동화→표준화→제품 개선", "sent_ids": ["duties-2", "preferred-1"], "quote": quote}
    return {**base, **changes}


FACT = {
    "fact_id": "T1", "summary": "시리즈 B 투자 유치", "url": NEWS_URL,
    "published_at": "2026-10-01", "quote": "시리즈 B 투자를 유치하고 추론 플랫폼 인력을 두 배로",
}
HYPOTHESIS = {"hypothesis_id": "H1", "text": "추론 플랫폼 확장으로 운영 자동화 인력이 필요할 수 있다", "based_on": ["S1", "T1"]}
PROPOSAL = {
    "proposal_id": "P1", "kind": "new", "name": "장애 자동 복구 도구", "summary": "반복 장애를 스크립트로 복구",
    "signal_ids": ["S1"], "fact_ids": ["T1"], "why_this_company": "공고가 가장 중요하게 본다는 자동화 루프를 그대로 보여 줍니다",
    "deliverables": ["복구 스크립트"], "done_criteria": ["장애 3종 재현", "복구 문서"],
    "weekly_plan": ["장애 재현 환경과 스크립트", "복구 문서와 전후 측정"], "weeks": 2,
}


def stage_a_script(*submits: dict[str, Any]) -> list[Response]:
    """기준선 비교 + 웹 검색 → 페이지 열람 → 제출(들)."""
    search = Block(type="server_tool_use", id="srvtoolu_1", name="web_search", input={"query": "한빛AI 시리즈 B"})
    return [
        say(tool("compare_with_baseline", sent_ids=["duties-2", "required-1"]), search, container="cont_1"),
        say(tool("fetch_page", url=NEWS_URL)),
        *[say(tool("verify_report", **draft)) for draft in submits],
    ]


def run(posting, script: list[Response], materials: str | None = None, prep_weeks: int = 2,
        with_rewrites: bool = False, model: str = "test-model", **options):
    api = FakeAPI(script)
    result = run_agent(posting, prep_weeks=prep_weeks, materials_text=materials, api=api, model=model,
                       today=TODAY, page_fetcher=fake_fetcher, with_rewrites=with_rewrites, **options)
    return result, api


# ---------- 기본 흐름 ----------

def test_happy_path_without_materials(posting):
    draft_a = {"signals": [signal()], "facts": [FACT], "hypotheses": [HYPOTHESIS]}
    draft_b = {"diagnoses": [], "rewrites": [], "proposals": [PROPOSAL]}
    result, api = run(posting, stage_a_script(draft_a) + [say(tool("verify_report", **draft_b))])

    assert result.error is None
    report = result.report
    assert report.verified is True
    assert report.excluded_count == 0
    assert report.coverage is None  # 자료가 없으면 커버리지도 없다
    # 점수는 LLM이 아니라 코드가 붙인다
    assert report.signals[0].level == "strong" and report.signals[0].score == 9
    assert "Python 개발 경험" in report.common
    assert report.facts[0].stale is False
    assert [p.proposal_id for p in report.proposals] == ["P1"]
    assert len(api.calls) == 4


def test_loop_passes_container_and_logs_tools(posting):
    draft_a = {"signals": [signal()], "facts": [FACT]}
    script = stage_a_script(draft_a) + [say(tool("verify_report", proposals=[PROPOSAL]))]
    result, api = run(posting, script)

    assert "container" not in api.calls[0]
    assert api.calls[1]["container"] == "cont_1"
    names = [(e.kind, e.name) for e in result.events]
    assert ("web_search", "web_search") in names
    assert ("tool_call", "fetch_page") in names
    assert ("verify", "verify_report") in names


def test_stage_b_gets_only_verified_stage_a_without_page_text(posting):
    draft_a = {"signals": [signal()], "facts": [FACT], "hypotheses": [HYPOTHESIS]}
    script = stage_a_script(draft_a) + [say(tool("verify_report", proposals=[PROPOSAL]))]
    _, api = run(posting, script)

    stage_b_prompt = api.calls[3]["messages"][0]["content"]
    assert "S1" in stage_b_prompt and "시리즈 B 투자 유치" in stage_b_prompt
    assert "내부 일정" not in stage_b_prompt  # 웹 페이지 본문은 넣지 않는다 (PRD §7.4)
    assert "자료 없음" in stage_b_prompt


# ---------- 검증 → 1회 수정 → 제거 ----------

def test_failed_submit_gets_one_fix(posting):
    bad = {"signals": [signal(quote="자동화를 통해 제품을 개선하는 문화")], "facts": [FACT]}
    good = {"signals": [signal()], "facts": [FACT]}
    result, api = run(posting, stage_a_script(bad, good) + [say(tool("verify_report", proposals=[PROPOSAL]))])

    feedback = api.calls[3]["messages"][-1]["content"][0]
    assert '"passed": false' in feedback["content"] and "V1" in feedback["content"]
    assert result.report.excluded_count == 0
    assert result.report.verified is True


def test_second_failure_drops_item_and_dependent_hypothesis(posting):
    bad = {"signals": [signal(quote="자동화를 통해 제품을 개선하는 문화")], "facts": [FACT], "hypotheses": [HYPOTHESIS]}
    script = stage_a_script(bad, bad) + [say(tool("verify_report", proposals=[]))]
    result, _ = run(posting, script)

    report = result.report
    assert report.signals == [] and report.hypotheses == []
    assert [f.fact_id for f in report.facts] == ["T1"]
    assert report.excluded_count == 2  # 신호 1 + 그 신호에 기댄 가설 1


def test_weak_signal_is_dropped_by_code(posting):
    weak = signal(signal_id="S2", name="Python", sent_ids=["required-1"], quote="Python 개발 경험이 필요")
    draft = {"signals": [signal(), weak], "facts": [FACT]}
    result, _ = run(posting, stage_a_script(draft) + [say(tool("verify_report", proposals=[PROPOSAL]))])

    assert [s.signal_id for s in result.report.signals] == ["S1"]


def test_bad_submit_shape_is_tool_error_and_not_an_attempt(posting):
    script = stage_a_script({"signals": [{"signal_id": "S1"}]}, {"signals": [signal()], "facts": [FACT]})
    script.append(say(tool("verify_report", proposals=[PROPOSAL])))
    result, api = run(posting, script)

    error_result = api.calls[3]["messages"][-1]["content"][0]
    assert error_result["is_error"] is True
    assert result.report.verified is True


# ---------- 단계 B: 진단·고쳐 쓰기 ----------

def test_materials_are_masked_and_coverage_counts_strong_signals(posting):
    draft_a = {"signals": [signal()], "facts": [FACT]}
    draft_b = {
        "diagnoses": [{"signal_id": "S1", "verdict": "proven",
                       "evidence": [{"line_id": 3, "quote": "수동으로 재시작하던 작업을 Python으로 자동화"}]}],
        "rewrites": [{"rewrite_id": "R1", "line_id": 3, "signal_id": "S1",
                      "before": "수동으로 재시작하던 작업을 Python으로 자동화",
                      "after": "반복 장애의 수동 재시작을 Python 자동화로 표준화 ([채워 넣기: 줄어든 시간])"}],
        "proposals": [PROPOSAL],
    }
    result, api = run(posting, stage_a_script(draft_a) + [say(tool("verify_report", **draft_b))],
                      materials=MATERIALS, with_rewrites=True)

    stage_b_prompt = api.calls[3]["messages"][0]["content"]
    assert "010-1234-5678" not in stage_b_prompt and "hong@example.com" not in stage_b_prompt
    assert result.report.coverage.strong_total == 1 and result.report.coverage.proven == 1
    assert result.report.verified is True


def test_trap_word_from_posting_in_rewrite_is_removed(posting):
    """함정 요구사항: 공고에만 있는 기술명(Terraform)을 고쳐 쓴 문장에 끼워 넣으면 제거된다 (V6)."""
    draft_a = {"signals": [signal()], "facts": [FACT]}
    trap = {
        "rewrites": [{"rewrite_id": "R1", "line_id": 3, "signal_id": "S1",
                      "before": "수동으로 재시작하던 작업을 Python으로 자동화",
                      "after": "Terraform과 Python으로 장애 복구를 자동화해 30% 단축"}],
        "proposals": [PROPOSAL],
    }
    script = stage_a_script(draft_a) + [say(tool("verify_report", **trap)), say(tool("verify_report", **trap))]
    result, api = run(posting, script, materials=MATERIALS, with_rewrites=True)

    feedback = api.calls[4]["messages"][-1]["content"][0]["content"]
    assert "Terraform" in feedback and "30" in feedback
    assert result.report.rewrites == []
    assert [p.proposal_id for p in result.report.proposals] == ["P1"]
    assert result.report.excluded_count == 1


def test_proposal_without_materials_ignores_diagnoses(posting):
    draft_a = {"signals": [signal()], "facts": [FACT]}
    draft_b = {"diagnoses": [{"signal_id": "S1", "verdict": "missing"}], "proposals": [PROPOSAL]}
    result, _ = run(posting, stage_a_script(draft_a) + [say(tool("verify_report", **draft_b))])

    assert result.report.diagnoses == []


# ---------- 한도·실패 ----------

def test_turn_limit_without_submit_returns_error(posting):
    script = [say(tool("compare_with_baseline", sent_ids=["duties-1"])) for _ in range(MAX_TURNS)]
    result, api = run(posting, script)

    assert result.report is None and result.error
    assert len(api.calls) == MAX_TURNS


def test_end_turn_without_submit_is_nudged_once(posting):
    text = Block(type="text", text="분석을 마쳤습니다.")
    script = [say(text, stop="end_turn"), say(text, stop="end_turn")]
    result, api = run(posting, script)

    assert result.report is None
    assert "verify_report" in api.calls[1]["messages"][-1]["content"]


def test_page_fetch_errors_are_returned_to_model(posting):
    draft_a = {"signals": [signal()], "facts": []}
    script = [say(tool("fetch_page", url="https://other.example.com/x")),
              say(tool("verify_report", **draft_a)),
              say(tool("verify_report", proposals=[{**PROPOSAL, "fact_ids": []}]))]
    result, api = run(posting, script)

    assert api.calls[1]["messages"][-1]["content"][0]["is_error"] is True
    assert result.report.facts == []


# ---------- 공고 준비 (F1) ----------

def test_prepare_posting_prefers_pasted_text():
    posting = prepare_posting(url="https://careers.example.com/1", text="[주요 업무]\n- 장애 대응 자동화 스크립트 작성")
    assert posting.url == "https://careers.example.com/1"
    assert posting.sentences[0].section == "duties"


def test_prepare_posting_needs_input():
    assert isinstance(prepare_posting(), ToolError)


def test_rewrites_are_off_by_default(posting):
    """F5는 P1 (D23): 기본 실행에서는 고쳐 쓰기를 요청하지도, 받지도 않는다."""
    draft_a = {"signals": [signal()], "facts": [FACT]}
    draft_b = {
        "rewrites": [{"rewrite_id": "R1", "line_id": 3, "signal_id": "S1",
                      "before": "수동으로 재시작하던 작업을 Python으로 자동화", "after": "Python 자동화"}],
        "proposals": [PROPOSAL],
    }
    result, api = run(posting, stage_a_script(draft_a) + [say(tool("verify_report", **draft_b))], materials=MATERIALS)

    assert "하지 않습니다" in api.calls[3]["system"]
    assert result.report.rewrites == []


# ---------- 동향의 '최근' 기준 (D28) ----------

def test_old_facts_dropped_and_newest_first(posting):
    old = {**FACT, "fact_id": "T0", "published_at": "2025-11-01"}
    draft = {"signals": [signal()], "facts": [old, FACT]}
    result, api = run(posting, stage_a_script(draft) + [say(tool("verify_report", proposals=[PROPOSAL]))])

    assert [f.fact_id for f in result.report.facts] == ["T1"]
    assert "T0" not in api.calls[3]["messages"][0]["content"]  # 단계 B에는 남은 동향만 간다


# ---------- 비용 (D29) ----------

def test_requests_use_cache_and_effort_and_usage_is_summed(posting):
    draft_a = {"signals": [signal()], "facts": [FACT]}
    script = stage_a_script(draft_a) + [say(tool("verify_report", proposals=[PROPOSAL]))]
    script[0].usage = Usage(input_tokens=1000, output_tokens=100, server_tool_use=ServerUse(2))
    script[1].usage = Usage(input_tokens=100, cache_read_input_tokens=5000, output_tokens=100)
    result, api = run(posting, script, model="claude-sonnet-5-5")

    assert api.calls[0]["cache_control"] == {"type": "ephemeral"}
    assert api.calls[0]["output_config"] == {"effort": "medium"}
    assert api.calls[0]["tools"][2]["max_uses"] == 3
    u = result.usage
    assert (u.requests, u.input_tokens, u.cache_read_tokens, u.web_searches) == (4, 3100, 5000, 2)
    expected = (3100 * 2 + 400 * 10 + 5000 * 0.10) / 1e6 + 2 * 0.01
    assert abs(u.cost_usd("claude-sonnet-5-5") - expected) < 1e-9
    assert any(e.name == "usage" and "$" in e.detail for e in result.events)


def test_fetch_page_stops_after_repeated_failures(posting):
    bad = [say(tool("fetch_page", url=f"https://other.example.com/{i}"), tool("score_signals", candidates=[signal()]))
           for i in range(MAX_FETCH_ERRORS + 1)]
    script = bad + [say(tool("verify_report", signals=[signal()])),
                    say(tool("verify_report", proposals=[{**PROPOSAL, "fact_ids": []}]))]
    _, api = run(posting, script)

    last_fetch = api.calls[MAX_FETCH_ERRORS + 1]["messages"][-1]["content"][0]["content"]
    assert "더 열지 않습니다" in last_fetch


def test_repeated_error_turns_stop_the_stage(posting):
    script = [say(tool("compare_with_baseline", sent_ids=["nope-1"])) for _ in range(5)]
    result, api = run(posting, script)

    assert result.report is None and "다시" in result.error
    assert len(api.calls) == 3
    assert any(e.name == "repeated_errors" for e in result.events)


# ---------- 보고 싶은 부분만 (D31) ----------

def test_without_trends_no_search_tools(posting):
    script = [say(tool("verify_report", signals=[signal()], facts=[FACT])),
              say(tool("verify_report", proposals=[{**PROPOSAL, "fact_ids": []}]))]
    result, api = run(posting, script, include_trends=False)

    names = [t["name"] for t in api.calls[0]["tools"]]
    assert "web_search" not in names and "fetch_page" not in names
    assert "찾지 않습니다" in api.calls[0]["system"]
    assert result.report.facts == [] and result.report.include_trends is False


def test_without_proposals_and_materials_skips_stage_b(posting):
    result, api = run(posting, stage_a_script({"signals": [signal()], "facts": [FACT]}), include_proposals=False)

    assert len(api.calls) == 3
    assert result.report.proposals == [] and result.report.verified is True


def test_materials_without_proposals_runs_diagnosis_only(posting):
    draft_b = {"diagnoses": [{"signal_id": "S1", "verdict": "missing"}], "proposals": [PROPOSAL]}
    script = stage_a_script({"signals": [signal()], "facts": [FACT]}) + [say(tool("verify_report", **draft_b))]
    result, api = run(posting, script, materials=MATERIALS, include_proposals=False)

    assert "하지 않습니다" in api.calls[3]["system"]
    assert result.report.proposals == [] and len(result.report.diagnoses) == 1


# ---------- 제출 전 확인: 후보 문장·동향 건수 (D33, D34) ----------

def test_candidates_are_listed_in_prompt(posting):
    _, api = run(posting, stage_a_script({"signals": [signal()], "facts": [FACT]})
                 + [say(tool("verify_report", proposals=[PROPOSAL]))])

    prompt = api.calls[0]["messages"][0]["content"]
    assert "- duties-2 (강조어 · 위치 · 산출물) · [반드시 다룸]" in prompt


def test_uncovered_must_cover_sentence_gets_one_reminder(posting):
    other = signal(signal_id="S2", name="문서화", sent_ids=["preferred-1"], quote="장애 대응 과정을 문서로 남겨 표준화")
    first = {"signals": [other], "facts": [FACT]}
    fixed = {"signals": [signal(), other], "facts": [FACT]}
    script = stage_a_script(first, fixed) + [say(tool("verify_report", proposals=[PROPOSAL]))]
    result, api = run(posting, script)

    reminder = api.calls[3]["messages"][-1]["content"][0]["content"]
    assert "precheck" in reminder and "duties-2" in reminder
    assert [s.signal_id for s in result.report.signals] == ["S1", "S2"]
    assert result.report.excluded_count == 0  # 안내는 제출 횟수에 넣지 않는다


def test_skipped_with_reason_counts_as_covered(posting):
    other = signal(signal_id="S2", name="문서화", sent_ids=["preferred-1"], quote="장애 대응 과정을 문서로 남겨 표준화")
    draft = {"signals": [other], "facts": [FACT], "skipped": [{"sent_id": "duties-2", "reason": "테스트"}]}
    result, api = run(posting, stage_a_script(draft), include_proposals=False)

    assert len(api.calls) == 3  # 다시 제출하라는 안내 없이 끝난다
    assert [s.signal_id for s in result.report.signals] == ["S2"]


def test_too_few_facts_asks_once_for_more(posting, monkeypatch):
    monkeypatch.setattr(agent_module, "MIN_FACTS", 2)
    draft = {"signals": [signal()], "facts": [FACT]}
    script = stage_a_script(draft, draft) + [say(tool("verify_report", proposals=[PROPOSAL]))]
    result, api = run(posting, script)

    reminder = api.calls[3]["messages"][-1]["content"][0]["content"]
    assert "동향이 1건입니다" in reminder
    assert [f.fact_id for f in result.report.facts] == ["T1"]  # 두 번째 제출은 그대로 받는다
