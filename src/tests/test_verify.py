from datetime import date

import pytest

from conftest import NEWS_URL, NOW, TODAY
from jdlens.models import Diagnosis, Evidence, Fact, Hypothesis, Proposal, Report, Rewrite, StageAResult
from jdlens.tools import verify as v


def _fact(**changes) -> Fact:
    base = dict(
        fact_id="T1", summary="시리즈 B 투자 유치", url=NEWS_URL,
        published_at=date(2026, 10, 1), quote="시리즈 B 투자를 유치하고 추론 플랫폼 인력을 두 배로",
    )
    return Fact(**{**base, **changes})


def _proposal(**changes) -> Proposal:
    base = dict(
        proposal_id="P1", kind="new", name="장애 자동 복구 도구", summary="s", signal_ids=["S1"],
        deliverables=["스크립트"], done_criteria=["재현 가능한 장애 3종", "복구 문서"], weeks=2,
        weekly_plan=["장애 재현 환경", "복구 스크립트와 문서"],
    )
    return Proposal(**{**base, **changes})


def _rewrite(after: str, before: str = "수동으로 재시작하던 작업을 Python으로 자동화") -> Rewrite:
    return Rewrite(rewrite_id="R1", line_id=2, signal_id="S1", before=before, after=after)


# ---------- V1 공고 인용 ----------

def test_v1_pass_ignores_whitespace(strong_signal, ctx):
    signal = strong_signal.model_copy(update={"quote": "자동화 스크립트로  만들어\n표준화한 뒤 제품 개선으로 연결"})
    assert v.check_v1(signal, ctx).status == "pass"


@pytest.mark.parametrize("quote", ["자동화를 통해 제품을 개선하는 문화", "표준화한 뒤"])
def test_v1_fail_when_missing_or_too_short(strong_signal, ctx, quote):
    assert v.check_v1(strong_signal.model_copy(update={"quote": quote}), ctx).status == "fail"


# ---------- V2 외부 인용 ----------

def test_v2_pass(ctx):
    assert v.check_v2(_fact(url=NEWS_URL + "/#top"), ctx).status == "pass"


def test_v2_fail_when_quote_not_on_page(ctx):
    assert v.check_v2(_fact(quote="한빛AI가 글로벌 1위에 올랐다고 밝혔다"), ctx).status == "fail"


def test_v2_fail_when_url_was_never_fetched(ctx):
    assert v.check_v2(_fact(url="https://other.example.com/x"), ctx).status == "fail"


# ---------- V3 날짜 ----------

def test_v3_pass(ctx):
    assert v.check_v3(_fact(), ctx).status == "pass"


def test_v3_fail_without_date(ctx):
    assert v.check_v3(_fact(published_at=None), ctx).status == "fail"


def test_v3_fail_when_date_differs_from_page(ctx):
    assert v.check_v3(_fact(published_at=date(2026, 11, 1)), ctx).status == "fail"


def test_v3_old_fact_is_stale_not_failed(ctx):
    old = date(2025, 6, 1)
    ctx.pages[NEWS_URL].published_at = old
    fact = _fact(published_at=old)
    assert v.check_v3(fact, ctx).status == "pass"
    assert v.mark_stale([fact, _fact(fact_id="T2")], TODAY)[0].stale is True
    assert v.mark_stale([fact, _fact(fact_id="T2")], TODAY)[1].stale is False


@pytest.mark.parametrize(("published", "stale", "old"), [
    (date(2026, 8, 20), False, False),  # 4개월 전: 최근
    (date(2026, 4, 15), True, False),   # 8개월 전: 지난 소식
    (date(2025, 11, 1), True, True),    # 13개월 전: 리포트에서 뺀다
])
def test_recency_bands(published, stale, old):
    fact = _fact(published_at=published)
    assert v.mark_stale([fact], TODAY)[0].stale is stale
    assert v.too_old(fact, TODAY) is old


# ---------- V4 공통 위장 ----------

def test_v4_pass_when_any_sentence_is_unique(strong_signal, ctx):
    signal = strong_signal.model_copy(update={"sent_ids": ["duties-2", "required-1"]})
    assert v.check_v4(signal, ctx).status == "pass"


def test_v4_fail_when_all_sentences_are_common(strong_signal, ctx):
    signal = strong_signal.model_copy(update={"sent_ids": ["required-1", "required-2"]})
    assert v.check_v4(signal, ctx).status == "fail"


# ---------- V5 내 자료 인용 ----------

def test_v5_pass(ctx):
    proven = Diagnosis(signal_id="S1", verdict="proven", evidence=[Evidence(line_id=2, quote="Python으로 자동화")])
    assert v.check_v5(proven, ctx).status == "pass"
    assert v.check_v5(Diagnosis(signal_id="S2", verdict="missing"), ctx).status == "pass"


@pytest.mark.parametrize("evidence", [
    [],
    [Evidence(line_id=9, quote="Python으로 자동화")],
    [Evidence(line_id=1, quote="Python으로 자동화")],
])
def test_v5_fail(ctx, evidence):
    diagnosis = Diagnosis(signal_id="S1", verdict="partial", evidence=evidence)
    assert v.check_v5(diagnosis, ctx).status == "fail"


# ---------- V6 지어내기 ----------

def test_v6_pass_with_blanks(ctx):
    after = "반복 장애를 Python 스크립트로 자동화해 복구 시간을 [채워 넣기: 단축된 시간 30분 → 5분]으로 줄임"
    assert v.check_v6(_rewrite(after), ctx).status == "pass"


@pytest.mark.parametrize("after,invented", [
    ("반복 장애를 Python과 Kubernetes Operator로 자동화", "Kubernetes"),
    ("반복 장애를 Python으로 자동화해 복구 시간 80% 단축", "80"),
])
def test_v6_fail_on_invented_tech_or_number(ctx, after, invented):
    result = v.check_v6(_rewrite(after), ctx)
    assert result.status == "fail" and invented in result.reason


def test_v6_fail_when_before_is_not_the_original_line(ctx):
    assert v.check_v6(_rewrite("Python으로 자동화", before="Go로 자동화"), ctx).status == "fail"


# ---------- V7 연결·기간 ----------

def test_v7_pass(strong_signal, ctx):
    assert v.check_v7(_proposal(), [strong_signal], ctx).status == "pass"


@pytest.mark.parametrize("changes", [
    {"signal_ids": ["S9"]},
    {"signal_ids": []},
    {"done_criteria": ["하나뿐"]},
    {"weeks": 3},
    {"weekly_plan": ["한 주치만"]},
    {"fact_ids": ["T9"]},
])
def test_v7_fail(strong_signal, ctx, changes):
    assert v.check_v7(_proposal(**changes), [strong_signal], ctx, {"T1"}).status == "fail"


def test_v7_pass_with_known_fact(strong_signal, ctx):
    assert v.check_v7(_proposal(fact_ids=["T1"]), [strong_signal], ctx, {"T1"}).status == "pass"


def test_v7_fail_when_only_linked_to_medium_signal(strong_signal, ctx):
    medium = strong_signal.model_copy(update={"level": "medium"})
    assert v.check_v7(_proposal(), [medium], ctx).status == "fail"


# ---------- 전체 ----------

def _report(strong_signal, **changes) -> Report:
    base = dict(
        fetched_at=NOW, as_of=TODAY, prep_weeks=2, signals=[strong_signal], facts=[_fact()],
        diagnoses=[Diagnosis(signal_id="S1", verdict="missing")], proposals=[_proposal()],
    )
    return Report(**{**base, **changes})


def test_verify_report_passes_clean_report(strong_signal, ctx):
    outcome = v.verify_report(_report(strong_signal), ctx)
    assert outcome.passed and {r.rule for r in outcome.results} == {"V1", "V2", "V3", "V4", "V5", "V7"}


def test_verify_report_lists_failures(strong_signal, ctx):
    report = _report(strong_signal, facts=[_fact(quote="본문에 없는 지어낸 인용문입니다")])
    outcome = v.verify_report(report, ctx)
    failed = [(r.item_id, r.rule) for r in outcome.results if r.status == "fail"]
    assert not outcome.passed and failed == [("T1", "V2")]


def test_drop_failed_removes_items_and_dependent_hypotheses(strong_signal, ctx):
    result = StageAResult(
        signals=[strong_signal],
        facts=[_fact(), _fact(fact_id="T2", quote="본문에 없는 지어낸 인용문입니다")],
        hypotheses=[
            Hypothesis(hypothesis_id="H1", text="추론 인력을 늘리는 중", based_on=["T1"]),
            Hypothesis(hypothesis_id="H2", text="근거가 사라진 가설", based_on=["T2"]),
        ],
    )
    cleaned, removed = v.drop_failed(result, v.verify_stage_a(result, ctx))
    assert removed == 2
    assert [f.fact_id for f in cleaned.facts] == ["T1"]
    assert [h.hypothesis_id for h in cleaned.hypotheses] == ["H1"]
    assert v.verify_stage_a(cleaned, ctx).passed
