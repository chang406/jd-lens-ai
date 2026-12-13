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


# ---------------- 검토 반영: 낱말 겹침이 아니라 개념·대상으로 판정 ----------------

ROBUST_POSTING = """\
주요업무
- GPU 서버 운영 상태를 확인하는 모니터링 대시보드를 직접 개발합니다
- 설치 절차서와 운영 가이드 문서를 작성하고 최신화합니다
"""


def _robust(mat: str):
    bl = load_baseline()
    p = parse_posting(ROBUST_POSTING)
    sigs = build_signals(p, classify(p, bl), bl)
    ds = {d.signal_id: d for d in diagnose(sigs, p, load_materials(mat), bl)}
    mon = next(s for s in sigs if "모니터링" in s.name or "대시보드" in s.name)
    doc = next(s for s in sigs if "문서" in s.name or "가이드" in s.name)
    return ds[mon.signal_id], ds[doc.signal_id]


def test_concept_synonym_alert_bot_proves_monitoring():
    """회귀: nvidia-smi 알림 봇은 '모니터링'과 같은 개념이다 (예전: 낱말이 달라 '없음')."""
    mon, _ = _robust("nvidia-smi 값을 주기적으로 읽어 사용률이 높으면 메신저로 알려 주는 알림 봇을 만들었습니다\n")
    assert mon.verdict == "proven" and mon.line_ids == [1]
    assert "모니터링" in mon.note
    assert "nvidia-smi" not in mon.note  # 내 자료를 인용하지 않는다


def test_incidental_word_is_not_the_object():
    """회귀: '문서 요약 챗봇'의 '문서'는 만든 대상이 아니다 → 운영 문서 신호는 증명이 아니다 (최대 일부)."""
    _, doc = _robust("LLM 기반 문서 요약 챗봇을 만들어 팀에 공유했습니다\n")
    assert doc.verdict in ("partial", "missing")
    _, doc2 = _robust("장애 대응 런북과 설치 가이드를 작성해 팀 위키에 올렸습니다\n")
    assert doc2.verdict == "proven"


def test_note_has_no_generic_terms():
    bl = load_baseline()
    p = parse_posting("주요업무\n- 단순히 데이터를 옮기는 업무가 아니라, 멀티모달 데이터 수집 파이프라인을 설계합니다\n")
    sigs = build_signals(p, classify(p, bl), bl)
    assert sigs
    d = diagnose(sigs, p, load_materials("카페 아르바이트\n"), bl)[0]
    assert d.verdict == "missing"
    for generic in ("단순히", "경험", "업무", "데이터,", "개발"):
        assert generic not in d.note


def test_object_slots():
    from jdlens.engine.diagnose import object_slots

    objs, acts = object_slots("LLM 기반 문서 요약 챗봇을 만들어 팀에 공유했습니다")
    assert "챗봇" in objs and "문서" not in objs
    objs, _ = object_slots("Grafana로 GPU 모니터링 대시보드를 구축했습니다")
    assert "대시보드" in objs and "모니터링" in objs and "grafana로" not in objs
    objs, acts = object_slots("Built an internal alerting service for GPU nodes")
    assert acts == ["built"] and "alerting" in objs
