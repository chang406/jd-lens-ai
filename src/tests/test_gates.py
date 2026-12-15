"""지원 걸림 조건 (engine/gates.py) — 합성 문장만 쓴다."""
from __future__ import annotations

from jdlens.engine.baseline import load_baseline
from jdlens.engine.classify import classify
from jdlens.engine.gates import find_gates
from jdlens.intake.posting import parse_posting
from jdlens.models import Posting, Sentence


def P(*rows: tuple[str, str]) -> Posting:
    counts: dict[str, int] = {}
    out = []
    for sec, text in rows:
        counts[sec] = counts.get(sec, 0) + 1
        out.append(Sentence(sent_id=f"{sec}-{counts[sec]}", section=sec, text=text))  # type: ignore[arg-type]
    return Posting(sentences=out)


def gates_of(p: Posting):
    return find_gates(p, classify(p, load_baseline()))


def test_experience_years_korean_and_english():
    p = P(
        ("required", "백엔드 또는 인프라 분야 실무 경력 5년 이상"),
        ("required", "At least 3 years of experience operating Kubernetes clusters"),
        ("required", "경력 2년차 이상의 엔지니어"),
    )
    gs = gates_of(p)
    exp = [g for g in gs if g.kind == "experience"]
    assert [(g.years, g.sent_ids) for g in exp] == [(5, ["required-1"]), (3, ["required-2"]), (2, ["required-3"])]
    assert exp[0].label == "경력 5년 이상"


def test_plus_years_and_merge_same_label():
    p = P(("required", "4+ years building ML platforms"), ("etc", "경력 4년 이상 지원 가능")) 
    exp = [g for g in gates_of(p) if g.kind == "experience"]
    assert len(exp) == 1 and exp[0].years == 4 and exp[0].sent_ids == ["required-1", "etc-1"]


def test_education_gates():
    p = P(
        ("required", "컴퓨터공학 석사 이상 학위 소지자"),
        ("required", "PhD in a related field"),
        ("required", "학력 무관, 실력으로 평가합니다"),
    )
    edu = [(g.label, g.sent_ids) for g in gates_of(p) if g.kind == "education"]
    assert edu == [("석사 이상 학위", ["required-1"]), ("박사 학위", ["required-2"])]


def test_other_hard_requirements():
    p = P(
        ("required", "정보처리기사 자격증 보유자"),
        ("required", "국내 취업 비자를 보유하신 분"),
        ("required", "아래 요건 중 3개 이상 충족하시는 분"),
        ("required", "Python은 필수입니다"),
        ("etc", "주 2회 판교 사무실 출근 가능하신 분"),
    )
    labels = [g.label for g in gates_of(p) if g.kind == "other"]
    assert labels == ["자격증·면허 필요", "취업 비자·근무 자격 필요", "요건 중 3개 이상 충족", "필수 조건", "근무 조건 충족 필요"]


def test_not_gates():
    p = P(
        ("preferred", "경력 10년 이상이면 더 좋아요"),          # 우대 섹션은 보지 않는다
        ("required", "3년 이상 경력이면 우대합니다"),          # 우대 문장
        ("intro", "저희는 업력 12년 이상의 회사입니다"),        # 회사 연혁 (경력 낱말 없음)
        ("duties", "석사 연구원과 함께 실험을 설계합니다"),    # 주요 업무는 보지 않는다
        ("required", "필수는 아니지만 Go 경험이 있으면 좋아요"),  # '필수 아님'
        ("required", "Docker 사용 경험"),
    )
    assert gates_of(p) == []


def test_intro_experience_needs_experience_word():
    p = P(("intro", "이 포지션은 실무 경력 7년 이상의 시니어를 찾습니다"))
    gs = gates_of(p)
    assert [(g.kind, g.years) for g in gs] == [("experience", 7)]


def test_heading_line_is_not_a_gate():
    p = parse_posting("필수 요건\n- Python 경험\n- 경력 3년 이상")
    gs = gates_of(p)
    assert [(g.kind, g.label) for g in gs] == [("experience", "경력 3년 이상")]


def test_pipeline_fills_gates_and_verify_drops_bad_ids():
    from datetime import date

    from jdlens.pipeline import analyze_text, reverify

    r = analyze_text("자격요건\n- 경력 3년 이상\n- 석사 이상 학위\n- Docker 경험", today=date(2026, 12, 13))
    kinds = {g.kind for g in r.gates}
    assert kinds == {"experience", "education"}
    ids = r.posting.ids()
    assert all(set(g.sent_ids) <= ids for g in r.gates)
    bad = r.model_copy(deep=True)
    bad.gates[0].sent_ids = ["required-99"]
    out = reverify(bad)
    assert len(out.gates) == len(r.gates) - 1
    assert any(v.rule == "V1" and v.item_id.startswith("걸림조건:") for v in out.excluded)


def test_deterministic():
    p = P(("required", "경력 3년 이상"), ("required", "석사 이상"))
    assert gates_of(p) == gates_of(p)


def test_entry_level_range_is_not_a_gate():
    """신입이 범위에 들거나 '연차 무관·신입 가능'이면 경력 연차는 걸림이 아니다 (A39)."""
    for text in ("회사 이름∙서울 강남구∙신입-경력 4년", "신입 ~ 3년 경력의 엔지니어", "경력 3년 이상 (신입 지원 가능)",
                 "작은 서비스라도 직접 출시해 본 분 (연차 무관, 신입 지원 가능)", "경력 무관, 5년 이상 경험이면 더 좋아요"):
        for sec in ("intro", "required"):
            exp = [g for g in gates_of(P((sec, text))) if g.kind == "experience"]
            assert exp == [], (sec, text, exp)


def test_posting_wide_entry_ok_drops_experience_gates():
    p = P(("intro", "회사 이름∙서울∙신입-경력 4년"), ("required", "백엔드 실무 경력 4년 이상"),
          ("required", "연차 무관, 신입 지원 가능합니다"))
    assert [g for g in gates_of(p) if g.kind == "experience"] == []


def test_range_label_and_max_only():
    exp = [g for g in gates_of(P(("required", "백엔드 경력 2~5년"))) if g.kind == "experience"]
    assert [(g.label, g.years) for g in exp] == [("경력 2~5년", 2)]
    # 상한만 있으면 걸림이 아니다
    assert [g for g in gates_of(P(("required", "경력 3년 이하의 주니어 엔지니어"))) if g.kind == "experience"] == []
    # "신입 불가"는 신입 가능이 아니다
    exp = [g for g in gates_of(P(("required", "경력 3년 이상 (신입 불가)"))) if g.kind == "experience"]
    assert [g.years for g in exp] == [3]
