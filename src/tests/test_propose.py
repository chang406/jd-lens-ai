from __future__ import annotations

from pathlib import Path

import pytest

from jdlens.engine.baseline import load_baseline
from jdlens.engine.classify import classify
from jdlens.engine.diagnose import diagnose
from jdlens.engine.materials import load_materials
from jdlens.engine.propose import propose
from jdlens.engine.signals import build_signals
from jdlens.intake.posting import parse_posting
from jdlens.models import PREP_SCOPES, Diagnosis, Posting, Signal

FIX = Path(__file__).parent / "fixtures"
NAMES = ["posting_synthetic_a.txt", "posting_synthetic_b.txt", "posting_synthetic_c.txt", "posting_wanted_style.txt"]


def build(name: str):
    bl = load_baseline()
    p = parse_posting((FIX / name).read_text(encoding="utf-8"))
    return bl, p, build_signals(p, classify(p, bl), bl)


def check_v7(props, signals, weeks):
    sids = {s.signal_id for s in signals}
    for pr in props:
        assert pr.signal_ids and set(pr.signal_ids) <= sids
        assert len(pr.done_criteria) >= 2
        assert pr.weeks == weeks <= 3
        assert len(pr.weekly_plan) == weeks
        assert pr.deliverables and pr.title and pr.one_liner and pr.why
    assert [p.proposal_id for p in props] == [f"P{i}" for i in range(1, len(props) + 1)]


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("weeks", [1, 2, 3])
def test_v7_without_diagnoses(name, weeks):
    bl, p, sigs = build(name)
    props = propose(sigs, p, [], weeks, bl)
    assert len(props) == min(3, max(2, len(sigs)))
    assert all(pr.kind == "new" for pr in props)
    check_v7(props, sigs, weeks)
    for pr in props:
        sig = next(s for s in sigs if s.signal_id == pr.signal_ids[0])
        assert sig.name in pr.why
        assert "[" in pr.why  # 섹션 이름


def test_scope_scales_with_weeks():
    bl, p, sigs = build("posting_synthetic_a.txt")
    n = [len(propose(sigs, p, [], w, bl)[0].deliverables) for w in (1, 2, 3)]
    assert n[0] < n[1] < n[2]
    assert PREP_SCOPES[3]


def test_archetype_mapping():
    bl, p, sigs = build("posting_synthetic_b.txt")
    titles = " ".join(pr.title for pr in propose(sigs, p, [], 2, bl))
    assert "대시보드" in titles
    bl, p, sigs = build("posting_wanted_style.txt")
    assert "비용" in propose(sigs, p, [], 2, bl)[0].title


def test_reinforce_when_partial_gap():
    bl, p, sigs = build("posting_synthetic_b.txt")
    assert len(sigs) >= 2
    diags = [
        Diagnosis(signal_id=sigs[0].signal_id, verdict="partial", line_ids=[1], note="x"),
        Diagnosis(signal_id=sigs[1].signal_id, verdict="proven", line_ids=[2], note="x"),
    ] + [Diagnosis(signal_id=s.signal_id, verdict="missing") for s in sigs[2:]]
    props = propose(sigs, p, diags, 2, bl)
    check_v7(props, sigs, 2)
    re_ = [x for x in props if x.kind == "reinforce"]
    assert len(re_) == 1 and re_[0].signal_ids == [sigs[0].signal_id]
    assert sigs[1].name in re_[0].why


def test_reinforce_from_real_diagnosis():
    bl, p, sigs = build("posting_synthetic_b.txt")
    m = load_materials("Wrote postmortem reports for 5 incidents.\n")
    ds = diagnose(sigs, p, m, bl)
    props = propose(sigs, p, ds, 3, bl)
    check_v7(props, sigs, 3)
    assert sum(x.kind == "reinforce" for x in props) == 1


def test_exactly_one_reinforce_when_materials_exist():
    bl, p, sigs = build("posting_synthetic_b.txt")
    for v in ("missing", "proven"):
        ds = [Diagnosis(signal_id=s.signal_id, verdict=v, line_ids=[4] if v == "proven" else []) for s in sigs]
        props = propose(sigs, p, ds, 2, bl)
        check_v7(props, sigs, 2)
        assert sum(x.kind == "reinforce" for x in props) == 1
        assert props[[x.kind for x in props].index("reinforce")].signal_ids == [sigs[0].signal_id]
    assert all(x.kind == "new" for x in propose(sigs, p, [], 2, bl))


def test_empty_and_single_signal_and_generic():
    bl, p, sigs = build("posting_synthetic_a.txt")
    assert propose([], p, [], 2, bl) == []
    one = [Signal(signal_id="S1", name="기이한 일", sent_ids=[p.sentences[0].sent_id], score=7, level="strong")]
    posting = Posting(sentences=[p.sentences[0].model_copy(update={"text": "우주 정원을 가꿉니다"})])
    props = propose(one, posting, [], 1, bl)
    assert len(props) == 2 and "기이한 일" in props[0].title
    assert len({x.title for x in props}) == 2
    check_v7(props, one, 1)


def test_deterministic():
    bl, p, sigs = build("posting_synthetic_b.txt")
    a = propose(sigs, p, [], 2, bl)
    b = propose(sigs, p, [], 2, bl)
    assert [x.model_dump() for x in a] == [x.model_dump() for x in b]


def test_tie_break_uses_signal_number_not_string():
    """회귀: 같은 강도·점수면 S2가 S10보다 먼저 (문자열 비교면 "S10" < "S2")."""
    bl, p, _ = build("posting_synthetic_a.txt")
    sid = p.sentences[0].sent_id
    sigs = [Signal(signal_id=f"S{n}", name=f"신호 {n}", sent_ids=[sid], score=6, level="strong") for n in (10, 2)]
    props = propose(sigs, p, [], 2, bl)
    assert props and props[0].signal_ids == ["S2"]
