from jdlens.models import SignalCandidate, ToolError
from jdlens.tools.baseline import compare_with_baseline, score_signals

# 주의: 합성 공고로 규칙을 확인한다. 골든(업스테이지) 테스트는 원문을 받은 뒤 추가한다.


def _candidate(signal_id, sent_ids):
    return SignalCandidate(signal_id=signal_id, name="n", sent_ids=sent_ids, quote="q")


def test_plain_python_requirement_is_common(posting, baseline):
    matches = {m.sent_id: m for m in compare_with_baseline(posting.sentences, baseline)}
    assert matches["required-1"].common and matches["required-1"].matched_item == "Python"
    assert matches["preferred-2"].common


def test_automation_loop_sentence_is_not_common(posting, baseline):
    matches = {m.sent_id: m for m in compare_with_baseline(posting.sentences, baseline)}
    assert not matches["duties-2"].common
    assert not matches["preferred-1"].common


def test_keyword_with_deliverable_word_is_not_common(posting, baseline):
    sentence = posting.sentences[0].model_copy(update={"text": "Python으로 운영 도구를 직접 만듭니다"})
    match = compare_with_baseline([sentence], baseline)[0]
    assert match.matched_item == "Python" and not match.common


def test_automation_loop_signal_is_strong(posting, baseline):
    score = score_signals([_candidate("S1", ["duties-2", "preferred-1"])], posting, baseline)[0]
    assert score.breakdown == {"강조어": 3, "위치": 2, "산출물": 2, "반복": 2}
    assert (score.score, score.level) == (9, "strong")


def test_preferred_only_signal_is_medium(posting, baseline):
    score = score_signals([_candidate("S2", ["preferred-1"])], posting, baseline)[0]
    assert score.breakdown == {"산출물": 2, "우대만": 1}
    assert score.level == "medium"


def test_weak_signal_is_excluded(posting, baseline):
    score = score_signals([_candidate("S3", ["required-3"])], posting, baseline)[0]
    assert score.score == 0 and score.level is None


def test_unknown_sentence_id_returns_error(posting, baseline):
    assert isinstance(score_signals([_candidate("S4", ["duties-99"])], posting, baseline), ToolError)


def test_same_input_same_output(posting, baseline):
    candidates = [_candidate("S1", ["duties-2", "preferred-1"])]
    assert score_signals(candidates, posting, baseline) == score_signals(candidates, posting, baseline)


def test_using_a_common_tool_stays_common(posting, baseline):
    # 산출물 단어가 있어도 만드는 동사가 없으면 공통이다 (D18)
    sentence = posting.sentences[0].model_copy(update={"text": "Prometheus나 Grafana로 지표를 살펴본 경험"})
    assert compare_with_baseline([sentence], baseline)[0].common


def test_company_constraint_is_not_common(posting, baseline):
    # 회사 환경·제약 표지어가 있으면 기준선 키워드가 있어도 접지 않는다 (D18)
    sentence = posting.sentences[0].model_copy(update={"text": "폐쇄망 환경에서 Kubernetes 클러스터 구축 경험"})
    match = compare_with_baseline([sentence], baseline)[0]
    assert match.matched_item == "Kubernetes" and not match.common


def test_generic_mlops_phrases_are_common(posting, baseline):
    texts = ["관련 분야 실무 경험 3년 이상", "모델 학습, 검증, 배포 자동화", "대규모 트래픽 처리·운영 경험"]
    sentences = [posting.sentences[0].model_copy(update={"text": t}) for t in texts]
    assert all(m.common for m in compare_with_baseline(sentences, baseline))
