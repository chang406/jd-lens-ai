"""신입 지원 가능·고용 형태 안내와 경력 조건 오독 (DECISION A42). 합성 문장만 쓴다."""
from __future__ import annotations

from datetime import date

import pytest
from test_gates import P, gates_of

from jdlens.engine.hiring import find_hiring
from jdlens.pipeline import analyze_text, reverify
from jdlens.report_md import to_markdown

TODAY = date(2026, 12, 16)


def notes(*rows, title=None):
    p = P(*rows)
    p.title = title
    return {n.kind: n for n in find_hiring(p, gates_of(p))}


def years(*rows):
    return [g.years for g in gates_of(P(*rows)) if g.kind == "experience"]


@pytest.mark.parametrize("text", [
    "신입도 지원할 수 있습니다.", "신입도 지원 가능해요", "신입분들의 지원을 환영합니다", "신입 환영", "신입 지원 가능",
    "신입도 합류할 수 있어요", "New grads are welcome",
])
def test_entry_sentence_drops_years_gate_and_gives_note(text):
    rows = (("required", text), ("required", "서버 개발 경력 3년 이상"))
    assert years(*rows) == []
    n = notes(*rows)["entry"]
    assert n.label == "신입 지원 가능" and n.sent_ids == ["required-1"]


@pytest.mark.parametrize("text", ["신입은 지원할 수 없습니다", "신입 지원 불가", "신입 지원은 가능하지 않습니다", "신입 교육을 맡을 수 있는 분"])
def test_entry_negative_is_not_entry(text):
    rows = (("required", text), ("required", "서버 개발 경력 3년 이상"))
    assert years(*rows) == [3]
    assert "entry" not in notes(*rows)


def test_approximate_years_are_not_a_minimum():
    assert years(("required", "서버 개발 경력 2년 안팎을 생각하고 있습니다")) == []
    assert years(("required", "경력 4년 내외")) == []
    assert years(("required", "최소 경력 3년 정도는 필요합니다")) == [3]
    assert years(("required", "경력 3년 이상 5년 내외")) == [3]


def test_entry_range_needs_no_years_gate():
    assert notes(title="서버 개발자 (신입/경력)")["entry"].from_title
    assert "entry" not in notes(("required", "경력 3년 이상"), title="서버 개발자 (신입/경력)")
    # 기타 칸에는 사이트의 다른 공고가 섞일 수 있다
    assert notes(("etc", "다른 회사 영업직 신입/경력")) == {}
    assert notes(("required", "연차 무관"))["entry"].label == "경력 연차 무관"


def test_project_sentence_changes_action():
    n = notes(("required", "신입도 지원할 수 있습니다."), ("required", "학교 과제나 개인 프로젝트에서 얻은 경험도 좋습니다."))["entry"]
    assert n.sent_ids == ["required-1", "required-2"] and "직접 만든 것" in n.action
    assert "프로젝트" not in notes(("required", "신입 지원 가능"))["entry"].action


def test_employment_labels():
    n = notes(("etc", "채용 전환형 인턴 2명을 뽑습니다."), ("etc", "계약기간은 3개월입니다."),
              ("etc", "정규직 전환은 평가로 정합니다."), title="[인턴] 서버 개발자 (3개월)")["employment"]
    assert n.label == "인턴 3개월 · 전환형" and n.from_title and n.sent_ids == ["etc-1", "etc-2", "etc-3"]
    assert notes(("etc", "고용 형태: 계약직"), ("etc", "계약 기간: 1년"))["employment"].label == "계약직 1년"
    n = notes(("etc", "정규직 전환은 없습니다."), title="인턴 6개월")["employment"]
    assert n.label == "인턴 6개월" and "지원 전에" in n.action
    # 제목과 본문의 기간이 다르면 본문을 쓰고, 본문끼리 다르면 정하지 않는다
    assert notes(("etc", "인턴 기간 3개월"), ("etc", "계약 기간 6개월"), title="인턴")["employment"].label == "인턴"


def test_employment_not_from_experience_or_internal_words():
    assert notes(("preferred", "인턴 경험"), ("required", "인턴 경험도 경력으로 봅니다"), ("duties", "인턴 채용을 돕습니다"),
                 ("etc", "수습 기간 3개월"), ("required", "내부 시스템 운영"), title="Internal Tools Engineer") == {}


def test_report_end_to_end_and_reverify():
    text = ("주요 업무\n- 배치 서버 장애를 직접 만든 도구로 줄입니다\n자격 요건\n신입도 지원할 수 있습니다. 개발 경력 2년 안팎을 생각합니다.\n"
            "- Python 경험\n기타\n계약기간은 6개월입니다.")
    r = analyze_text(text, title="[인턴] 배치 엔지니어 (전환형)", today=TODAY)
    assert r.gates == [] and [h.label for h in r.hiring] == ["신입 지원 가능", "인턴 6개월 · 전환형"]
    assert "공고에 적힌 것만" in r.brief.intros["gates"]
    md = to_markdown(r)
    assert "**신입 지원 가능** (지원 자격)" in md and "[공고 제목]" in md and "경력 2년" not in md.replace("개발 경력 2년 안팎", "")
    bad = r.model_copy(deep=True)
    bad.hiring[0].sent_ids = ["required-99"]
    out = reverify(bad)
    assert [h.kind for h in out.hiring] == ["employment"]
    assert any(v.item_id.startswith("채용안내:") for v in out.excluded)
