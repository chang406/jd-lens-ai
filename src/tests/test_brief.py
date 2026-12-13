"""첫 화면 한 장 요약 (DECISION A17)."""
from __future__ import annotations

from datetime import date
from pathlib import Path

from jdlens.brief import make_brief
from jdlens.models import AnalyzeOptions
from jdlens.pipeline import analyze_text, reverify

FIX = Path(__file__).parent / "fixtures"
TODAY = date(2026, 12, 13)
TEXT_A = (FIX / "posting_synthetic_a.txt").read_text(encoding="utf-8")


def test_brief_is_attached_and_small():
    r = analyze_text(TEXT_A, today=TODAY)
    b = r.brief
    assert b is not None and b == make_brief(r)
    assert 1 <= len(b.points) <= 3
    assert all(pt.signal_id in {s.signal_id for s in r.signals} for pt in b.points)
    assert b.headline.endswith(".") and "이 공고가 가장 강조하는 건" in b.headline  # 자른 글이 아니라 쓴 문장
    texts = [s.text for s in r.posting.sentences]
    assert all(pt.reason and pt.reason not in texts for pt in b.points)  # 근거 문장을 되풀이하지 않는다
    strong_first = [pt.level for pt in b.points]
    assert strong_first == sorted(strong_first, key=lambda lv: lv != "strong")
    assert b.next_action and b.next_target.endswith("-card")


def test_next_action_prefers_first_proposal():
    r = analyze_text(TEXT_A, today=TODAY)
    assert r.proposals and r.brief.next_target == "proposals-card"
    assert r.proposals[0].title in r.brief.next_action


def test_without_proposals_points_to_signals():
    r = analyze_text(TEXT_A, options=AnalyzeOptions(want_proposals=False), today=TODAY)
    assert not r.proposals
    assert r.brief.next_target in ("signals-card", "materials-card", "map-card")


def test_no_signals_headline():
    r = analyze_text("오늘 점심 메뉴는 김치찌개입니다.\n내일은 비가 온다고 합니다.", today=TODAY)
    assert not r.signals and r.brief.points == [] and r.brief.next_target == "map-card"


def test_reverify_rebuilds_brief():
    r = analyze_text(TEXT_A, today=TODAY)
    tampered = r.model_copy(deep=True)
    tampered.brief.headline = "조작된 요약"
    assert reverify(tampered).brief.headline != "조작된 요약"


def test_josa_follows_batchim():
    from jdlens.brief import josa
    assert josa("자동화", "이고", "고") == "고" and josa("설치", "을", "를") == "를"
    assert josa("문서 작성", "이고", "고") == "이고" and josa("대시보드", "과", "와") == "와"
    assert josa("Kubernetes", "이고", "고") == "이고" and josa("API", "을", "를") == "를"
