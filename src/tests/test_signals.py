"""F3 신호 테스트. 공고는 모두 직접 지어낸 합성 공고다."""
from __future__ import annotations

import pytest

from jdlens.engine.baseline import Baseline, load_baseline
from jdlens.engine.classify import classify
from jdlens.engine.signals import build_signals, candidate_score, level_of, score_group
from jdlens.models import Posting, Sentence, SentenceJudgement


@pytest.fixture(scope="module")
def bl() -> Baseline:
    return load_baseline()


def make_posting(rows: list[tuple[str, str]]) -> Posting:
    counts: dict[str, int] = {}
    out = []
    for sec, text in rows:
        counts[sec] = counts.get(sec, 0) + 1
        out.append(Sentence(sent_id=f"{sec}-{counts[sec]}", section=sec, text=text))  # type: ignore[arg-type]
    return Posting(sentences=out)


LOOP_POSTING = make_posting(
    [
        ("intro", "누리랩스는 기업용 문서 AI를 만드는 회사입니다."),
        (
            "intro",
            "저희 팀은 고객 문의를 분류 → 문서화 → 도구화 → 서비스 반영으로 연결하는 흐름을 가장 중요하게 생각합니다.",
        ),
        ("duties", "GPU 클러스터와 학습 파이프라인을 운영합니다."),
        ("duties", "반복되는 고객 문의를 도구화 스크립트로 만들어 문서화합니다."),
        ("duties", "Kueue 기반 큐잉으로 GPU 활용률을 높이는 스케줄링을 설계합니다."),
        ("required", "Python 개발 경험"),
        ("required", "Docker, Kubernetes 사용 경험"),
        ("preferred", "Kueue 또는 Volcano 스케줄러 운영 경험"),
        ("preferred", "오픈소스 프로젝트 기여 경험"),
        ("etc", "연차 15일, 점심 식대 제공"),
        ("etc", "서류 전형 > 1차 면접 > 최종 합격"),
    ]
)


def jmap(js: list[SentenceJudgement]) -> dict[str, SentenceJudgement]:
    return {j.sent_id: j for j in js}


def test_loop_sentence_is_unique_and_strong(bl):
    js = classify(LOOP_POSTING, bl)
    m = jmap(js)
    assert m["intro-2"].cls == "unique"
    assert m["required-1"].cls == "common"  # Python
    assert m["etc-1"].cls == "info" and m["etc-2"].cls == "info"
    assert m["intro-1"].cls == "info"

    sigs = build_signals(LOOP_POSTING, js, bl)
    loop = [s for s in sigs if "intro-2" in s.sent_ids]
    assert len(loop) == 1
    assert loop[0].level == "strong"
    assert loop[0].breakdown["emphasis"] == 3
    # Python 문장은 어떤 신호에도 없다
    assert not any("required-1" in s.sent_ids for s in sigs)


def test_grouping_across_sections_gives_repeat(bl):
    js = classify(LOOP_POSTING, bl)
    sigs = build_signals(LOOP_POSTING, js, bl)
    loop = next(s for s in sigs if "intro-2" in s.sent_ids)
    assert "duties-2" in loop.sent_ids  # 소개와 주요 업무의 같은 주제
    assert loop.breakdown.get("repeat") == 2

    kueue = next(s for s in sigs if "duties-3" in s.sent_ids)
    assert "preferred-1" in kueue.sent_ids  # tech:Kueue 공유
    assert kueue.breakdown.get("repeat") == 2
    assert kueue.breakdown.get("specific") == 1
    assert "preferred_only" not in kueue.breakdown


def test_signal_invariants(bl):
    js = classify(LOOP_POSTING, bl)
    m = jmap(js)
    sigs = build_signals(LOOP_POSTING, js, bl)
    assert sigs
    assert [s.signal_id for s in sigs] == [f"S{i}" for i in range(1, len(sigs) + 1)]
    scores = [s.score for s in sigs]
    assert scores == sorted(scores, reverse=True)
    ids = LOOP_POSTING.ids()
    for s in sigs:
        assert set(s.sent_ids) <= ids
        assert not all(m[i].cls == "common" for i in s.sent_ids)  # V4
        assert all(m[i].cls == "unique" for i in s.sent_ids)
        assert 0 < len(s.name) <= 30
        assert s.score == sum(s.breakdown.values())
        assert s.level == level_of(s.score)
        assert s.score >= 3
    assert len({s.name for s in sigs}) == len(sigs)


def test_score_group_breakdown(bl):
    p = make_posting(
        [
            ("duties", "장애 대응 도구를 개발하는 것이 가장 중요합니다."),
            ("preferred", "폐쇄망 환경 운영 경험"),
            ("preferred", "Slurm 운영 경험"),
        ]
    )
    js = classify(p, bl)
    score, bd = score_group(p, js, ["duties-1"], bl)
    assert bd == {"emphasis": 3, "position": 2, "making": 2}
    assert score == 7
    score, bd = score_group(p, js, ["preferred-1", "preferred-2"], bl)
    assert bd == {"specific": 1, "preferred_only": 1}
    assert score == 2
    score, bd = score_group(p, js, ["duties-1", "preferred-1"], bl)
    assert bd == {"emphasis": 3, "position": 2, "making": 2, "repeat": 2, "specific": 1}
    assert score == 10


def test_levels():
    assert level_of(6) == "strong"
    assert level_of(5) == "medium"
    assert level_of(3) == "medium"
    assert level_of(2) is None


def test_low_score_dropped(bl):
    p = make_posting([("preferred", "Slurm 운영 경험"), ("required", "Python 개발 경험")])
    js = classify(p, bl)
    assert jmap(js)["preferred-1"].cls == "unique"
    assert build_signals(p, js, bl) == []  # 1 + 1 = 2점 → 제외


def test_candidate_score(bl):
    p = LOOP_POSTING
    js = classify(p, bl)
    m = jmap(js)
    s = {x.sent_id: x for x in p.sentences}
    assert candidate_score(s["intro-2"], m["intro-2"], bl) >= 5
    assert candidate_score(s["required-1"], m["required-1"], bl) == 0
    assert candidate_score(s["etc-1"], m["etc-1"], bl) == 0


def test_tie_broken_by_first_appearance(bl):
    p = make_posting(
        [
            ("duties", "Keycloak 연동 인증 체계를 구축합니다."),
            ("duties", "온프레미스 고객사 설치를 지원합니다."),
        ]
    )
    js = classify(p, bl)
    sigs = build_signals(p, js, bl)
    assert [s.sent_ids for s in sigs] == [["duties-1"], ["duties-2"]]
    assert sigs[0].score == sigs[1].score


def test_english_posting(bl):
    p = make_posting(
        [
            ("intro", "We run the inference platform for every product team. We care about cost per request."),
            ("duties", "Build an internal dashboard that shows cost per model"),
            ("required", "3+ years of Python"),
            ("etc", "Remote friendly"),
        ]
    )
    js = classify(p, bl)
    m = jmap(js)
    assert m["required-1"].cls == "common"
    assert m["etc-1"].cls == "info"
    sigs = build_signals(p, js, bl)
    top = sigs[0]
    assert set(top.sent_ids) == {"intro-1", "duties-1"}
    assert top.level == "strong"


def test_deterministic(bl):
    a = build_signals(LOOP_POSTING, classify(LOOP_POSTING, bl), bl)
    b = build_signals(LOOP_POSTING, classify(LOOP_POSTING, bl), bl)
    assert [s.model_dump() for s in a] == [s.model_dump() for s in b]
