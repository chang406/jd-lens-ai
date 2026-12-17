"""필수/우대 구분 (F13, engine/tier.py) — 합성 공고와 지어낸 신호만 쓴다."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from jdlens.brief import make_brief
from jdlens.engine.tier import assign_tiers, signal_tier, tier_of_sections, tier_rank
from jdlens.intake.posting import parse_posting
from jdlens.models import Signal
from jdlens.pipeline import analyze_text, reverify
from jdlens.report_md import to_markdown

FIX = Path(__file__).parent / "fixtures"
TODAY = date(2026, 12, 13)
MAT = "Kubernetes 클러스터를 운영했습니다\nGit으로 협업했습니다\n"


@pytest.mark.parametrize("sections, expected", [
    (["required"], "required"),
    (["preferred", "required"], "required"),
    (["intro", "duties"], "duties"),
    (["duties", "required", "preferred"], "required"),
    (["preferred"], "preferred"),
    (["preferred", "intro"], "preferred"),
    (["intro", "etc"], "intro"),
    (["etc"], "etc"),
    ([], "etc"),
    (["unknown"], "etc"),
])
def test_tier_of_sections(sections, expected):
    assert tier_of_sections(sections) == expected


def test_tier_rank_order():
    ranks = [tier_rank(t) for t in ("required", "duties", "preferred", "intro", "etc", "unknown")]
    assert ranks == sorted(ranks) and len(set(ranks)) == len(ranks)


POSTING = """\
[주요 업무]
- 학습 작업 대기열 도구 개발
[자격 요건]
- 학습 작업 대기열 운영 경험
[우대 사항]
- 사내 문서화 경험
"""


def _sig(sid: str, ids: list[str], tier: str = "etc") -> Signal:
    return Signal(signal_id=sid, name=sid, sent_ids=ids, score=4, level="strong", tier=tier)  # type: ignore[arg-type]


def test_signal_tier_uses_heaviest_section():
    p = parse_posting(POSTING)
    secs = {s.section for s in p.sentences}
    assert {"duties", "required", "preferred"} <= secs
    ids = {s.section: s.sent_id for s in p.sentences}
    assert signal_tier(_sig("S1", [ids["duties"], ids["required"]]), p) == "required"
    assert signal_tier(_sig("S2", [ids["preferred"], ids["duties"]]), p) == "duties"
    assert signal_tier(_sig("S3", [ids["preferred"]]), p) == "preferred"
    assert signal_tier(_sig("S4", ["없는-1"]), p) == "etc"  # 공고에 없는 문장은 무게가 없다


def test_assign_tiers_overrides_given_value():
    """AI가 묶음을 바꾸거나 클라이언트가 tier를 고쳐 보내도 근거 문장으로 다시 정한다."""
    p = parse_posting(POSTING)
    pref = next(s.sent_id for s in p.sentences if s.section == "preferred")
    out = assign_tiers([_sig("S1", [pref], tier="required")], p)
    assert out[0].tier == "preferred"
    assert assign_tiers([_sig("S1", [pref], tier="required")], None)[0].tier == "required"


# 합성 공고 3건의 기대값 (PRD F13 수용 기준)
EXPECTED = {
    "a": ["duties", "preferred"],
    "b": ["duties", "duties", "preferred"],
    "c": ["duties", "preferred"],
}


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_synthetic_postings_tiers(name):
    text = (FIX / f"posting_synthetic_{name}.txt").read_text(encoding="utf-8")
    r = analyze_text(text, materials_text=MAT, today=TODAY)
    assert [s.tier for s in r.signals] == EXPECTED[name]
    sec = {s.sent_id: s.section for s in r.posting.sentences}
    for s in r.signals:
        assert s.tier == tier_of_sections(sec[i] for i in s.sent_ids)
    # 한눈에 보기 점도 같은 tier
    tiers = {s.signal_id: s.tier for s in r.signals}
    assert all(pt.tier == tiers[pt.signal_id] for pt in r.brief.points)


def test_reverify_recomputes_tampered_tier():
    text = (FIX / "posting_synthetic_a.txt").read_text(encoding="utf-8")
    r = analyze_text(text, today=TODAY)
    bad = r.model_copy(deep=True)
    for s in bad.signals:
        s.tier = "required"
    again = reverify(bad)
    assert [s.tier for s in again.signals] == [s.tier for s in r.signals]


def test_markdown_groups_by_tier():
    text = (FIX / "posting_synthetic_a.txt").read_text(encoding="utf-8")
    r = analyze_text(text, materials_text=MAT, today=TODAY)
    md = to_markdown(r)
    # 강도 표시와 섞지 않게 배지는 없고, 진단은 묶음 제목으로 나눈다
    heads = [ln for ln in md.splitlines() if ln.startswith("### S") or ln.startswith("- 강함") or ln.startswith("- 보통")]
    assert heads and not any("[주요 업무]" in ln or "[우대]" in ln or "[필수]" in ln for ln in heads)
    assert "**주요 업무에서 나온 신호 1개**" in md and "**우대 사항에서 나온 신호 1개**" in md
    assert "### 필수 요건" in md and "### 우대 사항" in md
    # 공통 요건 묶음 순서: 필수 → 업무 → 우대
    assert md.index("### 필수 요건") < md.index("### 주요 업무") < md.index("### 우대 사항")
    # 진단도 필수 → 업무 → 우대 순
    diag = md[md.index("## 내 자료 진단"):]
    order = [s.signal_id for s in sorted(r.signals, key=lambda s: tier_rank(s.tier))]
    pos = [diag.index(f"### {sid}.") for sid in order]
    assert pos == sorted(pos)


def test_brief_next_action_prefers_required_missing():
    """지금 할 일(제안이 없을 때)은 필수 신호의 빈칸부터 채운다."""
    text = (FIX / "posting_synthetic_a.txt").read_text(encoding="utf-8")
    r = analyze_text(text, materials_text=MAT, today=TODAY)
    r.proposals = []
    for d in r.diagnoses:
        d.verdict = "missing"
        d.line_ids = []
    pref = next(s for s in r.signals if s.tier == "preferred")
    duties = next(s for s in r.signals if s.tier == "duties")
    # 우대 신호를 순위 맨 앞으로 올려도 업무 신호가 먼저 나온다
    pref.score, pref.level = 99, "strong"
    b = make_brief(r)
    assert b.next_target == "materials-card" and duties.name in b.next_action
