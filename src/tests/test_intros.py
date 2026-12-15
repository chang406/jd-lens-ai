"""섹션 머리말에 결과 숫자를 넣은 기능 안내 (DECISION A36)."""
from __future__ import annotations

from datetime import date
from pathlib import Path

from jdlens.brief import section_intros
from jdlens.models import AnalyzeOptions
from jdlens.pipeline import analyze_text, reverify
from jdlens.report_md import SECTION_INTROS, to_markdown

FIX = Path(__file__).parent / "fixtures"
STATIC = Path(__file__).parents[1] / "jdlens" / "web" / "static"
TODAY = date(2026, 12, 13)
TEXT_A = (FIX / "posting_synthetic_a.txt").read_text(encoding="utf-8")
MATERIALS = "Docker로 학습 환경을 묶어 팀원 5명이 같은 환경을 쓰도록 했습니다.\n"
GATE_POSTING = "주요업무\n- 멀티테넌트 추론 서빙 계층에서 테넌트 간 격리를 설계합니다\n자격요건\n- 관련 경력 5년 이상\n- Docker 등 컨테이너 사용 경험\n"
JUDGMENT_WORDS = ("지원하세요", "지원하지 마", "보류하세요", "합격", "확률", "점수")


def test_intros_carry_result_counts():
    r = analyze_text(TEXT_A, materials_text=MATERIALS, today=TODAY)
    it = r.brief.intros
    n_common = sum(1 for j in r.judgements if j.cls == "common")
    assert r.signals and f"신호 {len(r.signals)}개" in it["brief"] and f"흔한 요건 {n_common}문장" in it["brief"]
    assert f"신호 {len(r.signals)}개" in it["signals"]
    seen = sum(1 for d in r.diagnoses if d.verdict != "missing")
    assert f"신호 {len(r.diagnoses)}개마다" in it["materials"] and f"{seen}개에서 보였어요" in it["materials"]
    assert f"프로젝트 {len(r.proposals)}개" in it["proposals"]


def test_intros_only_for_sections_with_results():
    """숫자가 0이면 그 섹션은 고정 문장을 쓴다. 내 자료·제안·걸림 조건이 없으면 머리말도 없다."""
    r = analyze_text(TEXT_A, options=AnalyzeOptions(want_proposals=False), today=TODAY)
    assert set(r.brief.intros) <= {"brief", "signals"}
    r2 = analyze_text(GATE_POSTING, today=TODAY)
    assert "조건 1개" in r2.brief.intros["gates"]


def test_intros_have_no_judgment_and_stay_short():
    r = analyze_text(TEXT_A, materials_text=MATERIALS, today=TODAY)
    for key, text in r.brief.intros.items():
        assert key in SECTION_INTROS
        assert not any(w in text for w in JUDGMENT_WORDS), key
        assert text.count(". ") <= 2, key  # 두세 문장 이내


def test_markdown_uses_filled_intros_and_reverify_rebuilds():
    r = analyze_text(TEXT_A, materials_text=MATERIALS, today=TODAY)
    md = to_markdown(r)
    for text in r.brief.intros.values():
        assert text in md
    assert SECTION_INTROS["requirements"] in md or "requirements" not in r.brief.intros
    r.brief.intros = {"brief": "가짜 머리말"}
    r2 = reverify(r)
    assert r2.brief.intros == section_intros(r2) and r2.brief.intros.get("brief") != "가짜 머리말"


def test_web_marks_intro_lines_and_fills_them():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    for key in SECTION_INTROS:
        assert f'data-intro="{key}"' in html, key
    assert "renderIntros(report);" in js and "report.brief.intros" in js
