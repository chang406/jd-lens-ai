from __future__ import annotations

from pathlib import Path

import pytest

from jdlens.engine.baseline import load_baseline
from jdlens.engine.classify import classify
from jdlens.engine.diagnose import coverage, diagnose
from jdlens.engine.materials import load_materials
from jdlens.engine.signals import build_signals
from jdlens.intake.posting import parse_posting

FIX = Path(__file__).parent / "fixtures"


def build(name: str):
    bl = load_baseline()
    p = parse_posting((FIX / name).read_text(encoding="utf-8"))
    js = classify(p, bl)
    return bl, p, build_signals(p, js, bl)


MAT_PROVEN = """\
사내 장애 대응을 자동화하는 스크립트를 만들어 반복 장애 대응 시간을 40% 줄였습니다.
장애 회고 문서를 표준화해 팀 위키에 정리했습니다.
Python으로 데이터 전처리 파이프라인 개발
"""
MAT_PARTIAL = """\
스크립트 사용법을 팀원에게 설명했습니다.
동아리 회계 담당
"""
MAT_NONE = """\
카페 아르바이트 3년
수학 교육 봉사 활동
"""


def test_proven_and_line_ids_exist():
    bl, p, sigs = build("posting_synthetic_a.txt")
    m = load_materials(MAT_PROVEN)
    ds = diagnose(sigs, p, m, bl)
    assert len(ds) == len(sigs) >= 1
    assert ds[0].verdict == "proven"
    ids = {ln.line_id for ln in m.lines}
    for d in ds:
        assert d.judged_by == "engine"
        assert len(d.line_ids) <= 3
        assert set(d.line_ids) <= ids
        if d.verdict in ("proven", "partial"):
            assert d.line_ids
        assert d.note
    # 줄 원문을 인용하지 않는다
    for d in ds:
        for ln in m.lines:
            assert ln.text not in d.note


def test_partial_when_overlap_without_cue():
    bl, p, sigs = build("posting_synthetic_a.txt")
    ds = diagnose(sigs, p, load_materials(MAT_PARTIAL), bl)
    assert ds[0].verdict == "partial"
    assert ds[0].line_ids == [1]


def test_missing_and_empty_materials():
    bl, p, sigs = build("posting_synthetic_a.txt")
    for text in (MAT_NONE, ""):
        ds = diagnose(sigs, p, load_materials(text), bl)
        assert all(d.verdict == "missing" and d.line_ids == [] for d in ds)


def test_english_posting_tech_terms():
    bl, p, sigs = build("posting_synthetic_b.txt")
    m = load_materials(
        "Built an internal dashboard showing cost per model, cutting GPU spend by 20%.\n"
        "Wrote postmortem reports for 5 incidents.\n"
    )
    ds = {d.signal_id: d for d in diagnose(sigs, p, m, bl)}
    assert ds["S1"].verdict == "proven"
    assert ds["S3"].verdict in ("proven", "partial")


def test_coverage_counts():
    bl, p, sigs = build("posting_synthetic_a.txt")
    ds = diagnose(sigs, p, load_materials(MAT_PROVEN), bl)
    cov = coverage(sigs, ds)
    strong = [s for s in sigs if s.level == "strong"]
    assert cov.strong_total == len(strong)
    assert cov.strong_proven == 1
    assert cov.strong_partial == 0
    cov0 = coverage(sigs, diagnose(sigs, p, load_materials(MAT_NONE), bl))
    assert (cov0.strong_proven, cov0.strong_partial) == (0, 0)


def test_deterministic():
    bl, p, sigs = build("posting_wanted_style.txt")
    m = load_materials(MAT_PROVEN)
    a = diagnose(sigs, p, m, bl)
    b = diagnose(sigs, p, m, bl)
    assert [d.model_dump() for d in a] == [d.model_dump() for d in b]
