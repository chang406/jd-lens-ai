from __future__ import annotations

from pathlib import Path

import pytest

from jdlens.engine.baseline import load_baseline
from jdlens.engine.chat import answer, retrieve
from jdlens.engine.classify import classify
from jdlens.intake.posting import parse_posting

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def ctx():
    bl = load_baseline()
    p = parse_posting((FIX / "posting_synthetic_a.txt").read_text(encoding="utf-8"))
    return p, classify(p, bl)


@pytest.fixture(scope="module")
def ctx_b():
    bl = load_baseline()
    p = parse_posting((FIX / "posting_synthetic_b.txt").read_text(encoding="utf-8"))
    return p, classify(p, bl)


def test_found_with_existing_ids(ctx):
    p, js = ctx
    a = answer("Terraform 경험이 필요한가요?", p, js)
    assert a.found and 1 <= len(a.sent_ids) <= 3
    assert set(a.sent_ids) <= p.ids()
    assert a.sent_ids[0] == next(s.sent_id for s in p.sentences if "Terraform" in s.text)
    assert a.answered_by == "engine"
    assert "Terraform 사용 경험" not in a.answer  # 문장 본문 미포함


def test_not_found(ctx):
    p, js = ctx
    a = answer("연봉이 얼마인가요?", p, js)
    assert not a.found and a.sent_ids == []
    assert a.answer.startswith("공고에서 연봉·급여 정보를 찾지 못했어요")
    a = answer("Rust를 쓰나요?", p, js)
    assert not a.found and a.answer.startswith("공고에서 관련 내용을 찾지 못했어요")


def test_intent_sections(ctx):
    p, js = ctx
    sec = {s.sent_id: s.section for s in p.sentences}
    ids = retrieve("우대 사항이 뭐예요?", p, js)
    assert ids and sec[ids[0]] == "preferred"
    ids = retrieve("주요 업무는 뭐예요?", p, js)
    assert ids and sec[ids[0]] == "duties"
    ids = retrieve("자격 요건 알려줘", p, js)
    assert ids and sec[ids[0]] == "required"
    ids = retrieve("어떤 팀이에요?", p, js)
    assert ids and sec[ids[0]] == "intro"
    ids = retrieve("기술 스택이 뭐야?", p, js)
    assert ids and all(sec[i] in ("duties", "required", "preferred") for i in ids)


def test_english_question(ctx_b):
    p, js = ctx_b
    a = answer("Do you care about cost per request?", p, js)
    assert a.found and set(a.sent_ids) <= p.ids()


def test_k_and_determinism(ctx):
    p, js = ctx
    r1 = retrieve("자동화 스크립트로 장애를 표준화하나요?", p, js, k=2)
    assert len(r1) <= 2 and r1 == retrieve("자동화 스크립트로 장애를 표준화하나요?", p, js, k=2)
    assert answer("우대 사항", p, js) == answer("우대 사항", p, js)
    assert retrieve("우대", p, None)  # judgements 없이도 동작


# ---------------- 검토 반영: 결론부터, 근무 조건은 물은 속성으로, 관련 없는 문장은 내지 않는다 ----------------

CHAT_POSTING = """\
주요업무
- 학습 클러스터 운영과 배포 자동화
자격요건
- Docker 등 컨테이너 사용 경험
- Python 개발 경험
우대사항
- Kubernetes 운영 경험
- Terraform 사용 경험
기타
- 계약직 인턴 6개월 (정규직 전환 검토)
- 근무지: 서울 강남
"""


@pytest.fixture(scope="module")
def ctx_c():
    bl = load_baseline()
    p = parse_posting(CHAT_POSTING)
    return p, classify(p, bl)


def _sec(p, sid):
    return next(s.section for s in p.sentences if s.sent_id == sid)


def test_preferred_only_conclusion_and_synonym(ctx_c):
    p, js = ctx_c
    a = answer("쿠버네티스 필수야?", p, js)  # 한글로 물어도 Kubernetes 문장을 찾는다
    assert a.found and a.answer.startswith("우대 사항이에요. 필수 요건은 아니에요.")
    assert _sec(p, a.sent_ids[0]) == "preferred"
    assert "Kubernetes 운영 경험" not in a.answer  # 문장 본문은 붙이지 않는다


def test_required_conclusion(ctx_c):
    p, js = ctx_c
    a = answer("도커 경험이 꼭 있어야 하나요?", p, js)
    assert a.found and a.answer.startswith("필수 요건이에요.")
    assert _sec(p, a.sent_ids[0]) == "required"


def test_employment_attribute_period(ctx_c):
    p, js = ctx_c
    a = answer("인턴 기간은 얼마나 돼요?", p, js)
    assert a.found and a.sent_ids and all(_sec(p, i) == "etc" for i in a.sent_ids)
    assert "6개월" in p.text_of(a.sent_ids[0])
    a = answer("정규직 전환 되나요?", p, js)
    assert a.found and "전환" in p.text_of(a.sent_ids[0])
    a = answer("근무지는 어디예요?", p, js)
    assert a.found and "서울" in p.text_of(a.sent_ids[0])


def test_employment_attribute_missing_is_not_found(ctx_c):
    p, js = ctx_c
    for q, label in (("원격 근무 가능해요?", "원격·재택 근무"), ("연봉은 얼마예요?", "연봉·급여")):
        a = answer(q, p, js)
        assert not a.found and a.sent_ids == []
        assert a.answer.startswith(f"공고에서 {label} 정보를 찾지 못했어요")
    assert retrieve("원격 근무 가능해요?", p, js) == []


def test_unrelated_sentences_are_not_found(ctx_c):
    p, js = ctx_c
    a = answer("Rust로 개발하나요?", p, js)
    assert not a.found and a.sent_ids == []
    # 의도 낱말(자격)이 있어도 용어가 없는 문장을 근거로 내지 않는다
    a = answer("Scala가 필수인가요?", p, js)
    assert not a.found


def test_employment_word_in_unrelated_sentence_is_not_period(ctx_c):
    from jdlens.models import Posting, Sentence

    p = Posting(sentences=[Sentence(sent_id="intro-1", section="intro", text="데이터를 제품 자산으로 전환합니다")])
    assert not answer("정규직 전환 돼요?", p, None).found


# ------------------------------------------------------------------ 바꿔 말한 질문 (A17)

PE_POSTING = """# title: 프로덕트 엔지니어
[팀 소개]
우리 팀은 공유 자전거 예약 경험을 만듭니다.
[제품 영역의 주인으로 일합니다]
이 팀의 엔지니어는 정해진 화면을 옮기는 사람이 아니라, 사용자의 진짜 문제를 찾아 끝까지 해결하는 사람입니다.
주요 업무
- 예약 화면을 설계하고 구현합니다
자격 요건
- TypeScript로 제품을 만든 경험이 있는 분
- 모호한 요구를 스스로 구체화해 끝까지 책임지는 분
- 동료와 활발히 소통하는 분
우대 사항
- A/B 테스트를 설계해 본 경험
"""


@pytest.fixture(scope="module")
def pe():
    bl = load_baseline()
    p = parse_posting(PE_POSTING)
    return p, classify(p, bl)


@pytest.mark.parametrize("q", [
    "이 팀은 어떤 능력을 중요시 하나요?",
    "어떤 사람을 원하나요?",
    "인재상이 뭐예요?",
    "필요한 역량은?",
    "이 회사가 중요하게 보는 자질은?",
    "What skills are important?",
])
def test_paraphrased_value_questions_found(pe, q):
    p, js = pe
    a = answer(q, p, js)
    assert a.found, q
    secs = {s.sent_id: s.section for s in p.sentences}
    assert any(secs[i] in ("required", "preferred") for i in a.sent_ids)
    assert retrieve(q, p, js)


def test_problem_question_uses_synonyms_and_skips_heading(pe):
    p, js = pe
    a = answer("이 팀은 어떤 문제를 가장 중요하게 보나요?", p, js)
    texts = [p.text_of(i) for i in a.sent_ids]
    assert a.found and any("진짜 문제" in t for t in texts)
    assert not any(t.startswith("[") for t in texts)  # 소제목 줄은 근거가 아니다


def test_heading_like_never_evidence(pe):
    from jdlens.engine.chat import is_heading_like
    p, js = pe
    assert is_heading_like("[제품 영역의 주인으로 일합니다]") and not is_heading_like("문제를 [끝까지] 해결합니다")
    for q in ["제품 영역의 주인은?", "주인으로 일하나요?"]:
        assert all(not is_heading_like(p.text_of(i)) for i in answer(q, p, js).sent_ids)


def _signal(sid, name, sent, level="strong", tier="required"):
    from jdlens.models import Signal
    return Signal(signal_id=sid, name=name, sent_ids=[sent], score=5, level=level, tier=tier)


def test_starters_gate_then_missing_signal():
    """시작 질문: 걸림 조건 → 내 자료에 없는 신호 순서, 모두 그 문장을 근거로 답이 나온다 (A57)."""
    from jdlens.engine.chat import MAX_STARTERS, starter_questions
    from jdlens.engine.gates import find_gates
    from jdlens.models import Diagnosis
    p = parse_posting((FIX / "posting_wanted_style.txt").read_text(encoding="utf-8"))
    js = classify(p, load_baseline())
    gates = find_gates(p, js)
    assert gates
    k8s = next(s.sent_id for s in p.sentences if "Kubernetes" in s.text)
    sig = _signal("S1", "Kubernetes 운영", k8s)
    diag = [Diagnosis(signal_id="S1", verdict="missing")]
    qs = starter_questions(p, js, [sig], diag, gates)
    assert qs[0].startswith(gates[0].label) and qs[1].startswith("Kubernetes 운영")
    assert 1 <= len(qs) <= MAX_STARTERS
    assert all(answer(q, p, js).found for q in qs)
    assert k8s in answer(qs[1], p, js).sent_ids
    assert qs == starter_questions(p, js, [sig], diag, gates)


def test_starters_skip_proven_and_unanswerable(ctx):
    """내 자료에 있는 신호와 공고에서 답을 못 찾는 질문은 시작 질문이 되지 않는다."""
    from jdlens.engine.chat import starter_questions
    from jdlens.models import Diagnosis
    p, js = ctx
    sent = next(s.sent_id for s in p.sentences if "Terraform" in s.text)
    proven = _signal("S1", "Terraform", sent)
    nowhere = _signal("S2", "양자 컴퓨팅 연구", sent)  # "연구"가 소개 문장의 "연구자"와만 겹친다
    qs = starter_questions(p, js, [proven, nowhere],
                           [Diagnosis(signal_id="S1", verdict="proven", line_ids=[1]),
                            Diagnosis(signal_id="S2", verdict="missing")], [])
    assert not any(q.startswith(("Terraform", "양자")) for q in qs)
    assert all(answer(q, p, js).found for q in qs)


def test_starters_without_materials_use_signals(ctx):
    """내 자료가 없으면(진단 없음) 신호를 강도 순으로 묻는다."""
    from jdlens.engine.chat import starter_questions
    p, js = ctx
    sent = next(s.sent_id for s in p.sentences if "Terraform" in s.text)
    qs = starter_questions(p, js, [_signal("S1", "Terraform", sent, level="medium", tier="preferred")], [], [])
    assert qs[0] == "Terraform, 꼭 있어야 하나요?" and len(qs) == 3
