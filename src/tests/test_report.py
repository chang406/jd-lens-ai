"""리포트 → 화면 섹션·Markdown (F8, CLAUDE.md §7)."""
from datetime import date

import pytest

from conftest import NEWS_URL, NOW, TODAY
from jdlens.models import Coverage, Diagnosis, Evidence, Fact, Hypothesis, Proposal, Report
from jdlens.report import sections, to_markdown


@pytest.fixture
def report(strong_signal) -> Report:
    return Report(
        common=["Python 개발 경험", "Docker, Kubernetes 사용 경험"],
        signals=[strong_signal.model_copy(update={"breakdown": {"강조어": 3, "위치": 2}})],
        facts=[Fact(fact_id="T1", summary="시리즈 B 투자 유치", url=NEWS_URL, published_at=date(2025, 6, 1),
                    quote="시리즈 B 투자를 유치하고", stale=True)],
        hypotheses=[Hypothesis(hypothesis_id="H1", text="운영 자동화 인력이 필요할 수 있다", based_on=["S1"])],
        diagnoses=[Diagnosis(signal_id="S1", verdict="proven",
                             evidence=[Evidence(line_id=2, quote="Python으로 자동화")])],
        proposals=[Proposal(proposal_id="P1", kind="new", name="장애 자동 복구 도구", summary="s", signal_ids=["S1"],
                            deliverables=["스크립트"], done_criteria=["장애 3종 재현", "복구 문서"], weeks=2,
                            fact_ids=["T1"], why_this_company="공고가 가장 중요하게 보는 자동화 루프",
                            weekly_plan=["장애 재현", "복구 도구와 문서"])],
        posting_url="https://careers.example.com/1", fetched_at=NOW, as_of=TODAY, prep_weeks=2,
        coverage=Coverage(strong_total=1, proven=1), excluded_count=2, verified=True,
    )


def test_report_starts_with_signals_and_folds_common(report):
    keys = [s.key for s in sections(report)]
    assert keys[0] == "signals"
    common = next(s for s in sections(report) if s.key == "common")
    assert common.folded and "Python 개발 경험" in common.body
    assert "<details>" in to_markdown(report)


def test_no_scores_only_levels_and_coverage(report):
    md = to_markdown(report)
    assert "(강함)" in md
    assert "강한 신호 1개 중 1개를 내 자료로 증명" in md
    assert "점" not in md.replace("시점", "")  # 점수를 보여주지 않는다
    assert "확률" not in md


def test_quotes_marked_verified_and_excluded_count_shown(report):
    md = to_markdown(report)
    assert "✓ 공고 원문과 일치" in md and "✓ 기사 원문과 일치" in md and "✓ 내 자료 원문과 일치" in md
    assert "제외 2건" in md


def test_unverified_report_never_says_verified(report):
    md = to_markdown(report.model_copy(update={"verified": False}))
    assert "원문과 일치" not in md
    assert "⚠" in md


def test_hypotheses_labeled_stale_marked_and_disclaimer(report):
    md = to_markdown(report)
    assert "**[가설]** 운영 자동화 인력이 필요할 수 있다" in md
    assert "지난 소식 (6개월 넘음)" in md
    assert "공식 입장이 아니며" in md and TODAY.isoformat() in md


def test_without_materials_no_diagnosis_section(report):
    bare = report.model_copy(update={"diagnoses": [], "coverage": None, "rewrites": []})
    keys = [s.key for s in sections(bare)]
    assert "diagnosis" not in keys and "rewrites" not in keys
    assert keys[-1] == "proposals"


def test_recency_rule_and_reason_are_stated(report):
    md = to_markdown(report)
    assert "기준일로부터 6개월 이내 (2026-06-13 이후)" in md
    assert "왜 6개월인가" in md
    assert "가장 최근 자료: 2025-06-01 (18개월 전)" in md
    assert "최근 3개월 안의 공개 자료는 찾지 못했습니다" in md


def test_fresh_news_has_no_warning(report):
    fresh = report.facts[0].model_copy(update={"published_at": date(2026, 11, 20), "stale": False})
    md = to_markdown(report.model_copy(update={"facts": [fresh]}))
    assert "(0개월 전)" in md and "찾지 못했습니다" not in md


def test_prep_time_is_explained(report):
    md = to_markdown(report)
    assert "주당 약 15시간 가정" in md and "도입 전후를 비교한 측정" in md


def test_proposal_shows_why_trend_and_weekly_plan(report):
    md = to_markdown(report)
    assert "**왜 이 회사에:** 공고가 가장 중요하게 보는 자동화 루프" in md
    assert "- 연결 동향: T1 시리즈 B 투자 유치" in md
    assert "  1. 장애 재현\n  2. 복구 도구와 문서" in md


def test_unselected_sections_are_hidden(report):
    keys = [s.key for s in sections(report.model_copy(update={"include_trends": False, "include_proposals": False}))]
    assert "facts" not in keys and "proposals" not in keys and keys[0] == "signals"


def test_prep_time_hidden_without_proposals(report):
    md = to_markdown(report.model_copy(update={"include_proposals": False}))
    assert "준비 기간" not in md
