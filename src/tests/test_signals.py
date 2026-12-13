"""F3 신호 테스트. 공고는 모두 직접 지어낸 합성 공고다."""
from __future__ import annotations

import pytest

from jdlens.engine.baseline import Baseline, load_baseline
from jdlens.engine.classify import classify
from jdlens.engine.classify import judge_sentence
from jdlens.engine.signals import NAME_MAX, build_signals, candidate_score, level_of, name_signal, score_group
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
        assert 0 < len(s.name) <= NAME_MAX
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


# ---------------- 이름 (기본 모드: 짧은 핵심 구절) ----------------

def _name(bl, section: str, text: str) -> str:
    sent = Sentence(sent_id=f"{section}-1", section=section, text=text)  # type: ignore[arg-type]
    return name_signal(sent, judge_sentence(sent, bl))


@pytest.mark.parametrize(
    "section,text,expected",
    [
        # "제목 — 설명": 제목 + 빠진 기술 값
        ("duties", "• GPU 스케줄링 — Kueue 기반 큐잉으로 학습 작업의 우선순위와 공정 분배를 설계합니다.",
         "Kueue 기반 GPU 스케줄링"),
        ("duties", "멀티테넌트 서빙 — 테넌트 간 자원을 격리하는 추론 계층을 운영합니다.", "멀티테넌트 서빙"),
        # 환경 값 구절 + 끝 명사구, "A하고 B" → "A·B"
        ("duties", "폐쇄망 고객사 환경에 온프레미스로 LLM 솔루션을 설치하고 운영합니다.",
         "폐쇄망 고객사 LLM 솔루션 설치·운영"),
        # 산출물 제작: 수식어 + 산출물 + 제작 동사
        ("duties", "학습 작업 실패 원인을 자동으로 분류하는 사내 진단 도구를 개발합니다.", "사내 진단 도구 개발"),
        ("duties", "모델 평가 결과를 리포트로 정리해 연구팀에 공유합니다.", "모델 평가 결과 리포트 정리"),
        ("preferred", "사내 교육 자료를 만들어 본 분", "사내 교육 자료 제작"),
        # 화살표 흐름
        ("intro", "저희 팀은 고객 문의를 분류 → 문서화 → 도구화 → 서비스 반영으로 연결하는 흐름을 가장 중요하게 생각합니다.",
         "문의 분류→문서화→도구화→서비스 반영"),
    ],
)
def test_signal_name_key_phrase(bl, section, text, expected):
    assert _name(bl, section, text) == expected


def test_signal_name_strips_time_company_and_labels(bl):
    n = _name(bl, "intro", "2025년 현재, 누리랩스는 의료 영상 판독 팀의 학습 인프라를 가장 중요하게 생각합니다.")
    assert not n.startswith("2025") and "누리랩스" not in n
    assert "의료 영상" in n and len(n) <= NAME_MAX
    n = _name(bl, "duties", "VPS·Agent: 금융권 고객의 규제 요건에 맞춘 감사 로그 체계를 설계합니다.")
    assert not n.startswith("VPS") and ":" not in n
    assert n.startswith("금융권") and len(n) <= NAME_MAX


def test_signal_name_keeps_subject_outside_intro(bl):
    # 소개가 아닌 섹션의 주어는 회사 이름이 아니라 기술일 수 있다
    n = _name(bl, "required", "Slurm은 반드시 직접 운영해 본 분")
    assert n.startswith("Slurm")


def test_signal_name_length_on_long_sentences(bl):
    for text in [
        "반도체 공정 데이터를 실시간으로 수집해 이상 탐지 모델에 공급하는 스트리밍 파이프라인을 구축합니다.",
        "Slurm과 InfiniBand 기반 HPC 클러스터를 수천 대 규모로 운영하고 장애를 줄이는 일을 맡습니다.",
        "GPU 활용률을 30% 이상 끌어올리는 것이 목표입니다.",
    ]:
        n = _name(bl, "duties", text)
        assert 0 < len(n) <= NAME_MAX, n
        assert not n.endswith(("합니다", "니다", "을", "를")), n


def test_signal_name_prefers_duties_sentence(bl):
    p = make_posting(
        [
            ("intro", "저희 팀은 폐쇄망 고객사의 설치 경험을 바탕으로 제품을 만드는 팀입니다."),
            ("duties", "폐쇄망 고객사 설치·점검을 돕는 진단 도구를 개발합니다."),
        ]
    )
    js = classify(p, bl)
    sigs = build_signals(p, js, bl)
    sig = next(s for s in sigs if "duties-1" in s.sent_ids)
    assert "도구" in sig.name and len(sig.name) <= NAME_MAX


def test_marketing_intro_never_becomes_signal(bl):
    p = make_posting(
        [
            ("intro", "2025년 현재, 누리랩스는 제조와 물류를 핵심 타겟으로 사업을 넓히고 있습니다."),
            ("intro", "현장 문서를 분석해 보고서 작성까지 전 과정을 자동화합니다."),
            ("duties", "Kueue 기반 큐잉으로 GPU 활용률을 높이는 스케줄링을 설계합니다."),
        ]
    )
    js = classify(p, bl)
    m = jmap(js)
    assert m["intro-1"].cls == "info" and m["intro-2"].cls == "info"
    sigs = build_signals(p, js, bl)
    assert all(i.startswith("duties") for s in sigs for i in s.sent_ids)


def test_score_group_counts_only_unique_sentences(bl):
    """회귀: 정보·공통 문장을 묶음에 넣어 위치·반복 점수를 부풀릴 수 없다 (V4)."""
    p = make_posting(
        [
            ("intro", "저희는 즐거운 회사입니다."),
            ("duties", "Kubernetes 클러스터 운영"),
            ("preferred", "폐쇄망 환경 운영 경험"),
            ("etc", "점심 제공"),
        ]
    )
    js = classify(p, bl)
    cls = {j.sent_id: j.cls for j in js}
    assert cls["intro-1"] == "info" and cls["etc-1"] == "info" and cls["preferred-1"] == "unique"
    assert score_group(p, js, ["intro-1", "etc-1"], bl) == (0, {})  # 정보만: 0점
    alone = score_group(p, js, ["preferred-1"], bl)
    assert score_group(p, js, ["preferred-1", "intro-1", "duties-1", "etc-1"], bl) == alone  # 섞어도 같은 점수


# ---------------- 묶기: 평균 연결 · 크기 상한 · 가치 연결 ----------------

from jdlens.engine.signals import MAX_GROUP, group_unique, value_clause_stems, value_link  # noqa: E402


def _u(sid: str, tags: list[str]) -> SentenceJudgement:
    return SentenceJudgement(sent_id=sid, cls="unique", specifics=tags, reason="고유: 테스트")


def test_no_single_link_chaining():
    # A–B 는 tech:Alpha 로, B–C 는 tech:Beta 로, C–D 는 tech:Gamma 로만 이어진다 (A–C, A–D, B–D 는 무관).
    # 단일 연결이면 A-B-C-D 한 덩어리가 되지만, 평균 연결은 절반 이상 이어진 묶음끼리만 합친다.
    p = make_posting(
        [
            ("duties", "Alpha 큐 설계"),
            ("duties", "Alpha 와 Beta 연동"),
            ("required", "Beta 와 Gamma 연동"),
            ("preferred", "Gamma 경험"),
        ]
    )
    js = [
        _u("duties-1", ["tech:Alpha"]),
        _u("duties-2", ["tech:Alpha", "tech:Beta"]),
        _u("required-1", ["tech:Beta", "tech:Gamma"]),
        _u("preferred-1", ["tech:Gamma"]),
    ]
    groups = group_unique(p, js)
    # 새 문장은 묶음의 절반 이상과 이어져야 들어간다: {A,B}+C(B 와만 연결, 1/2)는 되지만
    # D 는 {A,B,C} 가운데 C 하나와만 이어져(1/3) 들어가지 못한다. 양 끝 A·D 는 한 묶음이 아니다.
    assert max(len(g) for g in groups) <= 3
    assert not any("duties-1" in g and "preferred-1" in g for g in groups)
    assert sorted(sum(groups, [])) == sorted(j.sent_id for j in js)


def test_group_size_capped():
    rows = [("duties", f"Kueue 기반 스케줄링 과제 {k}") for k in range(8)]
    p = make_posting(rows)
    js = [_u(f"duties-{k + 1}", ["tech:Kueue"]) for k in range(8)]
    groups = group_unique(p, js)
    assert all(len(g) <= MAX_GROUP for g in groups)
    assert sorted(sum(groups, [])) == sorted(j.sent_id for j in js)


def test_grouping_deterministic_and_in_posting_order():
    rows = [("duties", f"Kueue 기반 스케줄링 과제 {k}") for k in range(8)]
    p = make_posting(rows)
    js = [_u(f"duties-{k + 1}", ["tech:Kueue"]) for k in range(8)]
    order = {s.sent_id: n for n, s in enumerate(p.sentences)}
    g1, g2 = group_unique(p, js), group_unique(p, list(reversed(js)))
    assert g1 == g2
    for g in g1:
        assert g == sorted(g, key=order.get)
    assert [order[g[0]] for g in g1] == sorted(order[g[0]] for g in g1)


VALUE_POSTING = make_posting(
    [
        (
            "intro",
            "저희는 고객 장애를 임시 조치로 마무리하지 않고, 재발 방지를 위한 검증과 배포 표준화를 가장 중요하게 생각합니다.",
        ),
        ("intro", "고객 장애 대응은 신입이 혼자 맡지 않으며 선배와 함께 처리합니다."),
        ("duties", "배포 전 검증을 표준화하는 사내 점검 스크립트를 개발합니다."),
        ("duties", "모델 서빙 지연을 줄이는 캐시 계층을 설계합니다."),
        ("preferred", "고객 장애 대응 과정에 선배와 함께 참여 가능하신 분"),
    ]
)


def test_value_clause_is_the_emphasized_clause(bl):
    js = jmap(classify(VALUE_POSTING, bl))
    s = VALUE_POSTING.sentences[0]
    stems = value_clause_stems(s, js["intro-1"])
    assert "표준화" in stems and "검증" in stems
    # 강조 앞 절("임시 조치로 마무리하지 않고")의 낱말은 핵심 절이 아니다
    assert "마무리하지" not in stems and "임시" not in stems


def test_value_link_rules(bl):
    js = jmap(classify(VALUE_POSTING, bl))
    v = VALUE_POSTING.sentences[0]
    sm = {s.sent_id: s for s in VALUE_POSTING.sentences}
    assert js["intro-1"].cls == "unique"
    # 다른 섹션, 핵심 절 줄기(검증·표준화)를 공유 → 연결
    assert value_link(v, js["intro-1"], sm["duties-1"], js["duties-1"])
    # 같은 주제가 아닌 업무 → 연결 없음
    assert not value_link(v, js["intro-1"], sm["duties-2"], js["duties-2"])
    # 같은 섹션은 잇지 않는다
    assert not value_link(v, js["intro-1"], sm["intro-2"], js["intro-2"])


def test_value_link_single_stem_needs_making():
    p = make_posting(
        [
            ("intro", "우리 팀은 모든 반복 작업의 자동화를 가장 중요하게 생각합니다."),
            ("duties", "배포 자동화 도구 개발"),
            ("duties", "장애 자동화 정책 검토"),
        ]
    )
    v_j = _u("intro-1", ["emphasis:가장", "value:중요하게 생각"])
    made = _u("duties-1", ["making:도구+자동화"])
    plain = _u("duties-2", ["focus:정책"])
    v, a, b = p.sentences
    assert value_clause_stems(v, v_j) >= {"자동화"}
    assert value_link(v, v_j, a, made)  # 겹친 줄기 1개(자동화)가 상대의 제작 근거 → 연결
    assert not value_link(v, v_j, b, plain)  # 겹친 줄기 1개뿐, 제작 근거 없음


def test_emphasized_value_joins_matching_duty_and_becomes_strong(bl):
    js = classify(VALUE_POSTING, bl)
    sigs = build_signals(VALUE_POSTING, js, bl)
    sig = next(s for s in sigs if "intro-1" in s.sent_ids)
    # 강조 문장은 앞 절의 "고객 장애" 낱말이 아니라 강조한 절(검증·표준화)로 묶인다
    assert "duties-1" in sig.sent_ids
    assert "intro-2" not in sig.sent_ids and "preferred-1" not in sig.sent_ids
    assert sig.level == "strong"
    assert sig.breakdown.get("repeat") == 2 and sig.breakdown.get("emphasis") == 3
    # 이름은 강조 문장에서 딴다
    assert "표준화" in sig.name or "검증" in sig.name


# ---------------- 검토 반영: '활용·사용'한 도구는 만든 것이 아니다 ----------------


@pytest.mark.parametrize("text", [
    "Copilot, Windsurf 같은 AI 코딩 도구를 활용해 리뷰 시간을 줄인 경험",
    "사내 배포 툴을 사용해 릴리스를 진행한 경험",
    "Grafana 같은 대시보드를 써 본 경험",
])
def test_used_deliverable_is_not_making(bl, text):
    j = judge_sentence(Sentence(sent_id="preferred-1", section="preferred", text=text), bl)
    assert not any(t.startswith("making:") for t in j.specifics)


def test_made_deliverable_still_making(bl):
    j = judge_sentence(Sentence(sent_id="duties-1", section="duties", text="반복 점검을 줄이는 사내 도구를 직접 개발합니다"), bl)
    assert any(t.startswith("making:도구") for t in j.specifics)


def test_used_tool_signal_name_says_use_not_build(bl):
    s = Sentence(sent_id="preferred-1", section="preferred", text="Copilot, Windsurf 같은 AI 코딩 도구를 활용해 리뷰 시간을 줄인 경험")
    j = judge_sentence(s, bl)
    name = name_signal(s, j)
    assert "개발" not in name and name.endswith("활용") and len(name) <= NAME_MAX
    assert "Copilot" in name
