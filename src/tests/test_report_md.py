"""report_md.to_markdown: 인용은 원문 글자, 점수·확률 미표시, 섹션 구성."""
from __future__ import annotations

import copy
import json
import re
from datetime import date
from pathlib import Path

import pytest

from jdlens import report_md
from jdlens.ai.provider import ReplayProvider, ReplayWebTools
from jdlens.models import AnalyzeOptions
from jdlens.pipeline import analyze_text
from jdlens.report_md import to_markdown

FIX = Path(__file__).parent / "fixtures"
HAPPY = json.loads((FIX / "replay" / "pipeline_happy.json").read_text(encoding="utf-8"))
TODAY = date(2026, 12, 13)
TEXT_A = (FIX / "posting_synthetic_a.txt").read_text(encoding="utf-8")
MATERIALS_A = (
    "홍길동 | hong@example.com\n"
    "○○대학교 컴퓨터공학과 졸업\n"
    "사내 배치 서버 장애가 반복되어 Python 스크립트로 재시작을 자동화했습니다.\n"
    "Docker로 학습 환경을 묶어 팀원 5명이 같은 환경을 쓰도록 했습니다.\n"
    "장애 대응 기록을 위키에 정리했습니다.\n"
)
QUOTE_RE = re.compile(r"^> (.+) `\[([a-z]+-\d+)\]`$", re.M)
LINE_QUOTE_RE = re.compile(r"^> (.+) `\[줄 (\d+)\]`$", re.M)


@pytest.fixture(scope="module")
def ai_report():
    return analyze_text(
        TEXT_A, title="[한빛AI] ML 플랫폼 엔지니어", materials_text=MATERIALS_A,
        options=AnalyzeOptions(want_trends=True), today=TODAY,
        provider=ReplayProvider(copy.deepcopy(HAPPY)), web=ReplayWebTools.from_fixture(copy.deepcopy(HAPPY)),
    )


@pytest.fixture(scope="module")
def basic_report():
    return analyze_text(TEXT_A, materials_text=MATERIALS_A, today=TODAY)


def test_header_and_disclaimer(basic_report):
    md = to_markdown(basic_report)
    assert md.startswith("# JD-Lens 분석")
    assert "회사 공식 입장이 아니며, 기준일 기준의 공개 자료 분석입니다" in md
    assert "기준일: 2026-12-13" in md
    assert "모드:" not in md and "기본 모드" in to_markdown(basic_report, include_usage=True)  # 개발자용 (A45)
    assert "## 사용량" not in md  # 기본 모드에서는 숨김


def test_brief_then_signals(ai_report):
    """맨 위는 한눈에 보기 (웹 첫 화면과 같은 요약), 그다음 신호 (A17)."""
    md = to_markdown(ai_report)
    heads = re.findall(r"^## (.+)$", md, re.M)
    assert heads[:2] == ["한눈에 보기", "이 공고만의 신호"]
    brief = md.split("## 한눈에 보기")[1].split("## 이 공고만의 신호")[0]
    assert "**지금 할 일**:" in brief and brief.count("\n- ") <= 5


@pytest.mark.parametrize("which", ["basic", "ai"])
def test_posting_quotes_are_exact_text(which, basic_report, ai_report):
    r = basic_report if which == "basic" else ai_report
    md = to_markdown(r)
    quotes = QUOTE_RE.findall(md)
    assert quotes, "인용이 하나는 있어야 한다"
    for text, sid in quotes:
        assert r.posting.text_of(sid) == text
    # 모든 신호의 근거 문장이 인용으로 그려졌다
    drawn = {sid for _, sid in quotes}
    assert {sid for s in r.signals for sid in s.sent_ids} <= drawn


def test_material_quotes_are_exact_text(ai_report):
    md = to_markdown(ai_report)
    quotes = LINE_QUOTE_RE.findall(md)
    assert quotes
    for text, lid in quotes:
        assert ai_report.materials.text_of(int(lid)) == text
    assert "hong@example.com" not in md


def test_rewrite_before_from_materials(ai_report):
    md = to_markdown(ai_report)
    for rw in ai_report.rewrites:
        before = ai_report.materials.text_of(rw.line_id)
        assert f"- Before `[줄 {rw.line_id}]`: {before}" in md
        assert f"- After: {rw.after}" in md


def test_usage_only_in_dev_mode(ai_report):
    """사용량·비용은 개발자용: 개발 모드에서만 내보낸다 (A18)."""
    assert "## 사용량" not in to_markdown(ai_report)
    assert "## 사용량" in to_markdown(ai_report, include_usage=True)


def test_ai_sections(ai_report):
    md = to_markdown(ai_report, include_usage=True)
    for head in ["## 내 자료 진단", "## 포트폴리오 제안", "## 이력서 고쳐 쓰기", "## 회사 알아보기", "### 테크 블로그", "### 최근 소식",
                 "## 가설", "## 공통 요구", "## 사용량"]:
        assert head in md
    assert "(지난 소식)" in md
    assert "가설 H1" in md
    assert f"## 제외 {len(ai_report.excluded)}건" in md
    assert "<details>" in md and "</details>" in md
    assert "LLM 호출: " in md and "비용: 약 $" in md
    assert "최소 버전" in md and "확장 (시간이 되면)" in md and "- [ ] " in md and "주차" not in md
    assert "강한 신호 1개 중 내 자료에 있음 0개, 일부 있음 1개" in md


def test_common_list_uses_posting_text(basic_report):
    md = to_markdown(basic_report)
    block = md.split("<details>")[1].split("</details>")[0]
    for j in basic_report.judgements:
        if j.cls == "common":
            assert f"{basic_report.posting.text_of(j.sent_id)} `[{j.sent_id}]`" in block


def test_no_score_or_probability_wording(basic_report, ai_report):
    for r in (basic_report, ai_report):
        md = to_markdown(r)
        for word in ("확률", "점수", "합격 가능"):
            assert word not in md
        # 신호 점수 숫자가 노출되지 않는다
        for s in r.signals:
            assert f"{s.score}점" not in md
    # 이 모듈이 가진 고정 문구에도 없다
    src = Path(report_md.__file__).read_text(encoding="utf-8")
    consts = [report_md.DISCLAIMER, *report_md.LEVEL_LABELS.values(), *report_md.VERDICT_LABELS.values(),
              *report_md.BREAKDOWN_WORDS.values(), *report_md.MODE_LABELS.values(), *report_md.RULE_LABELS.values()]
    for c in consts:
        assert "확률" not in c and "점수" not in c
    assert "확률" not in src.split('"""', 2)[2]


def test_no_signals_message():
    r = analyze_text("[자격 요건]\n- Python 개발 경험\n- Linux 환경에 대한 이해\n", today=TODAY)
    md = to_markdown(r)
    if not r.signals:
        assert "뚜렷이 다른 신호를 찾지 못했습니다" in md


def test_html_in_user_and_web_text_is_escaped(ai_report):
    """보안 검토 L5: 공고·자료·웹에서 온 `<`, `>`는 엔티티로. 일부러 넣는 <details> 틀은 그대로."""
    evil = '<img src=x onerror=alert(1)></details><script>x</script>'
    r = ai_report.model_copy(deep=True)
    r.posting.title = evil
    r.posting.source_url = "https://e.example/<script>"
    r.posting.sentences[0].text = evil
    for s in r.signals:
        s.name = evil
    for p in r.proposals:
        p.title, p.why, p.one_liner = evil, evil, evil
        p.minimum = [evil, evil]
    for f in r.facts:
        f.summary, f.quote = evil, evil
    r.notices = [evil]
    md = to_markdown(r)
    assert "<script" not in md and "<img" not in md
    assert "&lt;img src=x onerror=alert(1)&gt;" in md
    assert md.count("<details>") == 1 and md.count("</details>") == 1  # 틀만 남는다


# ---------------- 검토 반영: 걸림 조건은 맨 위, 요건 확인, "0개 중 0개" 없음 ----------------

GATE_POSTING = """\
주요업무
- 멀티테넌트 추론 서빙 계층에서 테넌트 간 격리를 설계합니다
자격요건
- 관련 경력 5년 이상
- Docker 등 컨테이너 사용 경험
- Kubernetes 운영 경험
"""


def test_gates_render_before_signals_and_requirement_checks():
    r = analyze_text(GATE_POSTING, materials_text="Docker로 서비스를 배포했습니다\n", today=TODAY)
    md = to_markdown(r)
    assert r.gates and "## 지원 전에 확인할 조건" in md
    assert md.index("## 지원 전에 확인할 조건") < md.index("## 이 공고만의 신호")
    assert "**경력 5년 이상**" in md and "> 관련 경력 5년 이상 `[required-1]`" in md
    assert "## 공통 요건과 내 자료" in md
    assert "[내 자료에 보임] 컨테이너: Docker 등 컨테이너 사용 경험" in md
    assert "[내 자료에 안 보임] Kubernetes" in md


def test_coverage_without_strong_signals_wording():
    r = analyze_text(GATE_POSTING, materials_text="Docker로 서비스를 배포했습니다\n", today=TODAY)
    assert r.coverage is not None and r.coverage.strong_total == 0
    md = to_markdown(r)
    assert "0개 중" not in md
    medium = sum(1 for s in r.signals if s.level == "medium")
    if medium:
        assert f"강한 신호가 없어 보통 신호 기준으로 요약해요: 보통 신호 {medium}개 중" in md
    r2 = analyze_text("자격요건\n- Python 개발 경험\n- Docker 사용 경험\n", materials_text="Python 개발\n", today=TODAY)
    assert not r2.signals
    md2 = to_markdown(r2)
    assert "0개 중" not in md2 and "고유 신호가 없어" in md2


def test_not_posting_warning_in_markdown():
    r = analyze_text("김치찌개 끓이는 법\n돼지고기를 볶다가 김치를 넣는다\n물을 붓고 20분 끓인다", today=TODAY)
    assert r.looks_like_posting is False
    assert "채용공고처럼 보이지 않아요" in to_markdown(r)
