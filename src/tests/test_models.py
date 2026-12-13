from datetime import date, datetime

import pytest
from pydantic import ValidationError

from jdlens.models import (
    Fact,
    FetchJobPostingInput,
    Hypothesis,
    Proposal,
    Report,
    SignalCandidate,
    tool_schema,
)


def test_tool_schema_is_generated_from_model():
    schema = tool_schema("fetch_job_posting", "공고를 가져온다", FetchJobPostingInput)
    assert schema["name"] == "fetch_job_posting"
    assert schema["input_schema"]["required"] == ["url"]


def test_fact_and_hypothesis_are_separate_models():
    assert not issubclass(Hypothesis, Fact)
    assert "url" not in Hypothesis.model_fields
    assert "quote" not in Hypothesis.model_fields


def test_signal_candidate_needs_at_least_one_sentence():
    with pytest.raises(ValidationError):
        SignalCandidate(signal_id="S1", name="자동화 루프", sent_ids=[], quote="문제를 해결하고 자동화")


def test_proposal_weeks_must_be_positive():
    with pytest.raises(ValidationError):
        Proposal(
            proposal_id="P1", kind="new", name="n", summary="s",
            signal_ids=["S1"], deliverables=["d"], done_criteria=["a", "b"], weeks=0,
        )


def test_report_is_unverified_by_default():
    report = Report(fetched_at=datetime(2026, 12, 13, 10, 0), as_of=date(2026, 12, 13), prep_weeks=2)
    assert report.verified is False
    assert report.excluded_count == 0
    assert report.coverage is None
