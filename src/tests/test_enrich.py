"""AI 보강 단계 테스트 (ReplayProvider 고정 응답, 네트워크·키 없음)."""
from __future__ import annotations

import copy
import json
from datetime import date
from pathlib import Path

import pytest

from jdlens.ai.enrich import (
    TrendsDraft,
    _check_trends,
    ai_chat,
    ai_diagnose,
    ai_name_signals,
    ai_propose,
    ai_rewrite,
    ai_trends,
    invented_tokens,
)
from jdlens.ai.news import NEWS_SITES, NewsCache, is_about, parse_page_age
from jdlens.ai.provider import ReplayProvider, ReplayWebTools
from jdlens.models import (
    ChatAnswer,
    Diagnosis,
    Fact,
    MaterialLine,
    Materials,
    Posting,
    Proposal,
    Sentence,
    SentenceJudgement,
    Signal,
)

REPLAY = Path(__file__).parent / "fixtures" / "replay"
HAPPY = json.loads((REPLAY / "happy.json").read_text(encoding="utf-8"))
BAD = json.loads((REPLAY / "violations.json").read_text(encoding="utf-8"))
TODAY = date(2026, 12, 13)

# ------------------------------------------------------------------ 입력 (models로 직접 구성)

SENTS = [
    ("intro-1", "intro", "한빛AI ML 플랫폼팀은 연구자가 모델을 더 빨리 실험하도록 돕는 팀입니다.", "info"),
    ("duties-1", "duties", "GPU 클러스터 운영과 학습 파이프라인 관리", "common"),
    ("duties-2", "duties", "반복되는 장애를 해결하고, 자동화 스크립트로 만들어 표준화한 뒤 제품 개선으로 연결하는 것을 가장 중요하게 생각합니다.", "unique"),
    ("required-1", "required", "Python 개발 경험", "common"),
    ("required-2", "required", "Docker, Kubernetes 사용 경험", "common"),
    ("required-3", "required", "Linux 환경에 대한 이해", "common"),
    ("preferred-1", "preferred", "장애 대응 과정을 문서로 남겨 표준화해 본 경험", "unique"),
    ("preferred-2", "preferred", "Terraform 사용 경험", "unique"),
    ("etc-1", "etc", "서류 전형 > 1차 면접 > 2차 면접", "info"),
]

POINTS = {"duties-2": 7, "preferred-1": 2, "preferred-2": 3, "intro-1": 0, "required-1": 0, "required-2": 0}


def fake_score(sent_ids: list[str]) -> tuple[int, dict[str, int]]:
    score = sum(POINTS.get(s, 0) for s in sent_ids)
    return score, {"fake": score}


@pytest.fixture
def posting() -> Posting:
    return Posting(title="ML 플랫폼 엔지니어", sentences=[Sentence(sent_id=i, section=sec, text=t) for i, sec, t, _ in SENTS])


@pytest.fixture
def judgements() -> list[SentenceJudgement]:
    return [SentenceJudgement(sent_id=i, cls=c, reason="테스트") for i, _, _, c in SENTS]


@pytest.fixture
def engine_signals() -> list[Signal]:
    return [
        Signal(signal_id="S1", name="장애·자동화·표준화", sent_ids=["duties-2", "preferred-1"], score=9, level="strong"),
        Signal(signal_id="S2", name="Terraform", sent_ids=["preferred-2"], score=3, level="medium"),
    ]


@pytest.fixture
def materials() -> Materials:
    texts = [
        "홍길동 | [연락처 가림]",
        "○○대학교 컴퓨터공학과 졸업",
        "사내 배치 서버 장애가 반복되어 Python 스크립트로 재시작을 자동화했습니다.",
        "Docker로 학습 환경을 묶어 팀원 5명이 같은 환경을 쓰도록 했습니다.",
        "장애 대응 기록을 위키에 정리했습니다.",
    ]
    return Materials(lines=[MaterialLine(line_id=n, text=t) for n, t in enumerate(texts, 1)], masked_count=1)


@pytest.fixture
def engine_diagnoses() -> list[Diagnosis]:
    return [
        Diagnosis(signal_id="S1", verdict="partial", line_ids=[3], note="엔진 진단"),
        Diagnosis(signal_id="S2", verdict="missing"),
    ]


def _proposal(pid: str, kind: str, title: str, sig: str = "S1") -> Proposal:
    return Proposal(proposal_id=pid, kind=kind, title=title, one_liner="엔진 제안", why="엔진",
                    signal_ids=[sig], deliverables=["결과물"], 
                    minimum=["기준 1", "기준 2"], extension=["확장"])


@pytest.fixture
def engine_proposals() -> list[Proposal]:
    return [_proposal("P1", "reinforce", "엔진 보강안"), _proposal("P2", "new", "엔진 새 제안", "S2")]


@pytest.fixture
def facts() -> list[Fact]:
    return [Fact(fact_id="T1", summary="스케줄러 표준화", url="https://blog.hanbit-ai.example/gpu-scheduler",
                 published_at=date(2026, 11, 20), quote="ML 플랫폼팀은 지난달 GPU 작업 스케줄러를")]


def replay(**overrides) -> ReplayProvider:
    data = copy.deepcopy(HAPPY)
    data.update(overrides)
    return ReplayProvider(data)


# ------------------------------------------------------------------ 계약: LLM 입력/스키마

def test_schemas_have_no_posting_or_material_quote_fields(posting, judgements, engine_signals):
    p = replay()
    ai_name_signals(p, posting, judgements, engine_signals, score_fn=fake_score)
    schema_text = json.dumps(p.calls[0]["schema"])
    assert "quote" not in schema_text and "text" not in json.loads(schema_text)["properties"]
    # 사용자 메시지에 문장 ID가 함께 간다
    assert "[duties-2]" in p.calls[0]["user"]
    assert "unique" in p.calls[0]["user"]


# ------------------------------------------------------------------ F3 신호

def test_name_signals_happy(posting, judgements, engine_signals):
    r = ai_name_signals(replay(), posting, judgements, engine_signals, score_fn=fake_score)
    assert r.used_ai and not r.violations and not r.notices
    assert [s.signal_id for s in r.value] == ["S1", "S2"]
    s1 = r.value[0]
    assert s1.name == "장애 해결을 자동화·표준화로 잇기"
    assert s1.sent_ids == ["duties-2", "preferred-1"]
    assert s1.score == 9 and s1.level == "strong" and s1.named_by == "ai"
    assert r.value[1].level == "medium"


def test_name_signals_violations(posting, judgements, engine_signals):
    r = ai_name_signals(ReplayProvider(BAD), posting, judgements, engine_signals, score_fn=fake_score)
    rules = sorted(v.rule for v in r.violations)
    assert rules == ["V1", "V4", "V4"]  # 공통만 / 정보(info)만 묶은 신호 모두 V4 (고유 근거 없음)
    assert "duties-99" in next(v.reason for v in r.violations if v.rule == "V1")
    assert {v.item_id for v in r.violations if v.rule == "V4"} == {"AI신호2:공통 요건만 모은 신호", "AI신호4:점수 낮은 신호"}
    # 유효한 AI 신호 1개 + AI가 빠뜨린 엔진 신호(Terraform)는 엔진 신호로 되살린다 (C3)
    assert [(s.name, s.named_by) for s in r.value] == [("장애 자동화", "ai"), ("Terraform", "engine")]
    assert r.value[0].signal_id == "S1" and r.value[1].signal_id == "S2"


def test_name_signals_invalid_shape_falls_back(posting, judgements, engine_signals):
    r = ai_name_signals(replay(name_signals={"groups": []}), posting, judgements, engine_signals, score_fn=fake_score)
    assert r.value == engine_signals and not r.used_ai
    assert "응답 형식 오류" in r.notices[0]


def test_name_signals_all_invalid_falls_back(posting, judgements, engine_signals):
    resp = {"signals": [{"name": "공통", "sent_ids": ["required-1"]}]}
    r = ai_name_signals(replay(name_signals=resp), posting, judgements, engine_signals, score_fn=fake_score)
    assert r.value == engine_signals and r.violations[0].rule == "V4" and r.notices


def test_name_signals_duplicate_ids_not_reused(posting, judgements, engine_signals):
    resp = {"signals": [{"name": "A", "sent_ids": ["duties-2", "preferred-2"]},
                        {"name": "B", "sent_ids": ["preferred-2", "preferred-2"]}]}
    r = ai_name_signals(replay(name_signals=resp), posting, judgements, engine_signals, score_fn=fake_score)
    assert [s.name for s in r.value] == ["A"]


# ------------------------------------------------------------------ F4 진단 (V5)

def test_diagnose_happy(posting, engine_signals, materials, engine_diagnoses):
    p = replay()
    r = ai_diagnose(p, engine_signals, posting, materials, engine_diagnoses)
    assert r.used_ai and not r.violations
    assert r.value[0].verdict == "partial" and r.value[0].line_ids == [3, 5] and r.value[0].judged_by == "ai"
    assert r.value[1].verdict == "missing" and r.value[1].line_ids == []
    assert "3: 사내 배치 서버" in p.calls[0]["user"]


def test_diagnose_v5_falls_back_per_signal(posting, engine_signals, materials, engine_diagnoses):
    r = ai_diagnose(ReplayProvider(BAD), engine_signals, posting, materials, engine_diagnoses)
    assert [v.rule for v in r.violations] == ["V5", "V5"]
    assert r.value == engine_diagnoses


def test_diagnose_missing_signal_uses_engine(posting, engine_signals, materials, engine_diagnoses):
    resp = {"diagnoses": [{"signal_id": "S1", "verdict": "proven", "line_ids": [3], "note": "좋음"}]}
    r = ai_diagnose(replay(diagnose=resp), engine_signals, posting, materials, engine_diagnoses)
    assert r.value[0].judged_by == "ai" and r.value[1] == engine_diagnoses[1]


def test_diagnose_without_materials_skips_call(posting, engine_signals, engine_diagnoses):
    p = replay()
    r = ai_diagnose(p, engine_signals, posting, None, engine_diagnoses)
    assert r.value == engine_diagnoses and p.calls == []


# ------------------------------------------------------------------ F5 제안 (V7)

def test_propose_happy(engine_signals, engine_diagnoses, engine_proposals, facts):
    r = ai_propose(replay(), engine_signals, engine_diagnoses, facts, engine_proposals)
    assert r.used_ai and not r.violations
    assert [p.proposal_id for p in r.value] == ["P1", "P2"]
    assert r.value[0].kind == "reinforce" and r.value[0].fact_ids == ["T1"]
    assert all(len(p.minimum) >= 2 and p.extension for p in r.value)


def test_propose_v7_drops_and_fills_with_engine(engine_signals, engine_diagnoses, engine_proposals):
    r = ai_propose(ReplayProvider(BAD), engine_signals, engine_diagnoses, [], engine_proposals)
    reasons = [v.reason for v in r.violations]
    assert all(v.rule == "V7" for v in r.violations)
    assert any("S9" in x for x in reasons)
    assert any("최소 버전" in x for x in reasons)
    assert any("확장 기준" in x for x in reasons)
    assert any("T7" in x for x in reasons)
    assert any("reinforce" in x for x in reasons)
    titles = [p.title for p in r.value]
    assert titles == ["통과하는 새 제안", "엔진 보강안"]  # 보강안은 엔진에서
    assert [p.proposal_id for p in r.value] == ["P1", "P2"]


def test_propose_without_materials_needs_no_reinforce(engine_signals, engine_proposals):
    resp = copy.deepcopy(HAPPY["propose"])
    resp["proposals"][0]["kind"] = "new"
    resp["proposals"][0]["fact_ids"] = []
    r = ai_propose(replay(propose=resp), engine_signals, [], [], engine_proposals)
    assert not r.violations and all(p.kind == "new" for p in r.value)


def test_propose_trims_to_two(engine_signals, engine_diagnoses, engine_proposals, facts):
    """AI가 3개를 내도 2개만 남긴다 (A17)."""
    resp = copy.deepcopy(HAPPY["propose"])
    extra = copy.deepcopy(resp["proposals"][1])
    extra["title"] = "세 번째 제안"
    resp["proposals"].append(extra)
    r = ai_propose(replay(propose=resp), engine_signals, engine_diagnoses, facts, engine_proposals)
    assert len(r.value) == 2 and "세 번째 제안" not in [p.title for p in r.value]


def test_propose_all_invalid_returns_engine(engine_signals, engine_diagnoses, engine_proposals):
    resp = {"proposals": [{"kind": "new", "title": "형식 오류"}]}
    r = ai_propose(replay(propose=resp), engine_signals, engine_diagnoses, [], engine_proposals)
    assert r.value == engine_proposals and not r.used_ai and r.violations[0].rule == "V7" and r.notices


# ------------------------------------------------------------------ F8 고쳐 쓰기 (V6)

def test_rewrite_happy(engine_signals, materials):
    r = ai_rewrite(replay(), engine_signals, materials)
    assert r.used_ai and not r.violations
    assert r.value[0].line_id == 3 and "[채워 넣기:" in r.value[0].after


def test_rewrite_v6(engine_signals, materials):
    r = ai_rewrite(ReplayProvider(BAD), engine_signals, materials)
    reasons = {v.item_id: v.reason for v in r.violations}
    assert all(v.rule == "V6" for v in r.violations)
    assert "Kubernetes" in reasons["고쳐쓰기:3"] and "CronJob" in reasons["고쳐쓰기:3"]
    assert "12" in reasons["고쳐쓰기:4"]
    assert "고쳐쓰기:99" in reasons
    assert len(r.value) == 1 and r.value[0].line_id == 4 and r.value[0].signal_ids == ["S1"]


@pytest.mark.parametrize(
    "after,original,bad",
    [
        ("CI/CD 파이프라인 구축", "CI/CD를 만들었다", []),
        ("C++ 로 3배 빠르게", "C++ 최적화로 3배", []),
        ("k8s에서 운영", "Kubernetes 운영", ["k8s"]),
        ("PyTorch 학습 [채워 넣기: 사용한 GPU 수 8장]", "pytorch 학습", []),
        ("응답 30% 단축", "응답 300ms 단축", ["30"]),
        ("배포 자동화 a 단계", "배포", []),
    ],
)
def test_invented_tokens(after, original, bad):
    assert invented_tokens(after, original) == bad


# ------------------------------------------------------------------ F6 대화 (V1)

ENGINE_ANSWER = ChatAnswer(question="q", answer="엔진 답", sent_ids=["duties-2"], found=True)


def test_chat_happy(posting):
    p = replay()
    r = ai_chat(p, "가장 중요하게 보는 것은?", posting, ["duties-2", "preferred-1"], ENGINE_ANSWER)
    assert r.used_ai and r.value.answered_by == "ai" and r.value.sent_ids == ["duties-2"]
    assert "[preferred-1]" in p.calls[0]["user"]


def test_chat_unknown_id_falls_back(posting):
    r = ai_chat(ReplayProvider(BAD), "q", posting, ["duties-2"], ENGINE_ANSWER)
    assert r.value == ENGINE_ANSWER and r.violations[0].rule == "V1" and "benefits-1" in r.violations[0].reason


def test_chat_not_found(posting):
    resp = {"answer": "공고에 없는 내용입니다.", "sent_ids": [], "found": False}
    r = ai_chat(replay(chat=resp), "연봉은?", posting, ["etc-1"], ENGINE_ANSWER)
    assert r.value.found is False and r.value.sent_ids == [] and r.value.answered_by == "ai"


def test_chat_found_without_ids_falls_back(posting):
    resp = {"answer": "근거 없이 답함", "sent_ids": [], "found": True}
    r = ai_chat(replay(chat=resp), "q", posting, ["duties-2"], ENGINE_ANSWER)
    assert r.value == ENGINE_ANSWER and r.violations[0].rule == "V1"


def test_chat_no_retrieved_still_calls_ai_with_whole_posting(posting):
    """낱말이 안 겹쳐 엔진 후보가 0개여도 AI를 부르고, 공고 전체를 넘긴다 (A17)."""
    p = replay()
    r = ai_chat(p, "이 팀은 어떤 능력을 중요시 하나요?", posting, ["nope-1"], ENGINE_ANSWER)
    assert r.used_ai and r.value.answered_by == "ai" and len(p.calls) == 1
    user = p.calls[0]["user"]
    assert all(f"[{s.sent_id}]" in user for s in posting.sentences)
    assert "먼저 볼 문장" not in user  # 후보가 없으면 그 칸도 없다


def test_chat_priority_ids_listed(posting):
    p = replay()
    ai_chat(p, "q", posting, ["preferred-1"], ENGINE_ANSWER)
    assert "## 먼저 볼 문장" in p.calls[0]["user"] and "[preferred-1]" in p.calls[0]["user"].split("## 먼저 볼 문장")[1]


def test_chat_heading_like_line_is_not_evidence():
    from jdlens.models import Sentence
    post = Posting(sentences=[
        Sentence(sent_id="intro-1", section="intro", text="[제품 문제 영역의 주인으로 일합니다]"),
        Sentence(sent_id="intro-2", section="intro", text="고객의 진짜 문제를 찾아 끝까지 해결하는 사람을 찾습니다."),
    ])
    p = replay(chat={"answer": "고객 문제를 끝까지 해결하는 사람을 원합니다.", "sent_ids": ["intro-2", "intro-1"], "found": True})
    r = ai_chat(p, "어떤 사람을 원하나요?", post, [], ENGINE_ANSWER)
    assert r.value.sent_ids == ["intro-2"]
    assert "(소제목) [제품 문제 영역의 주인으로 일합니다]" in p.calls[0]["user"]
    assert "[intro-1]" not in p.calls[0]["user"]
    only = replay(chat={"answer": "제목만 근거", "sent_ids": ["intro-1"], "found": True})
    r2 = ai_chat(only, "q", post, [], ENGINE_ANSWER)
    assert r2.value == ENGINE_ANSWER and r2.violations[0].rule == "V1" and r2.notices


def test_chat_fallback_says_why(posting):
    r = ai_chat(ReplayProvider(BAD), "q", posting, ["duties-2"], ENGINE_ANSWER)
    assert r.value == ENGINE_ANSWER and any("기본 답" in n for n in r.notices)


# ------------------------------------------------------------------ F7 동향 (V2·V3)

def test_trends_full_path(engine_signals):
    p = replay()
    web = ReplayWebTools.from_fixture(HAPPY)
    r = ai_trends(p, web, "한빛AI", engine_signals, TODAY)
    assert p.tasks_called() == ["trends_queries", "trends_pick", "trends"]
    assert web.domains == [NEWS_SITES]  # 정해 둔 사이트에서 충분히 찾으면 검색은 한 번 (A48)
    assert "https://not-in-results.example/x" not in web.fetched  # 검색 결과에 없던 URL은 열지 않음

    facts = r.value.facts
    assert [f.fact_id for f in facts] == ["T1", "T2"]
    t1, t2 = facts
    assert t1.url.endswith("gpu-scheduler") and t1.published_at == date(2026, 11, 20)  # 페이지 날짜 (LLM 날짜 아님)
    assert t1.stale is False
    assert t2.published_at == date(2026, 4, 1) and t2.stale is True
    assert t1.quote == "ML 플랫폼팀은 지난달 GPU 작업 스케줄러를 사내 표준으로 전환했습니다."

    v = {x.item_id: x for x in r.violations}
    # 12개월 초과·날짜 없는 기사는 요약에 보내지 않는다. 그래도 모델이 사실로 쓰면 V2가 막는다 (A48)
    sent = p.calls[-1]["user"]
    assert "2025-retro" not in sent and "undated" not in sent
    assert v["동향:F3"].rule == "V2" and v["동향:F4"].rule == "V2"

    hyps = r.value.hypotheses
    assert len(hyps) == 1 and hyps[0].based_on == ["T1", "S1"] and hyps[0].hypothesis_id == "H1"
    assert v["가설:AI2"].rule == "V1"  # 제거된 사실(F3)에 기댄 가설


def test_trends_v2_quote_and_url(engine_signals):
    resp = {"facts": [
        {"url": "https://blog.hanbit-ai.example/gpu-scheduler", "summary": "s", "quote": "스케줄러를 클라우드로 이전했습니다."},
        {"url": "https://unfetched.example/a", "summary": "s", "quote": "어디에도 없는 페이지 인용입니다."},
        {"url": "https://news.example/hanbit-ai-series-b", "summary": "s", "quote": "투자 유치"},
    ], "hypotheses": [{"text": "근거 없는 추론", "based_on": ["S9"]}]}
    r = ai_trends(replay(trends=resp), ReplayWebTools.from_fixture(HAPPY), "한빛AI", engine_signals, TODAY)
    assert r.value.facts == [] and r.value.hypotheses == []
    reasons = [(x.rule, x.reason) for x in r.violations]
    assert ("V2", "인용이 페이지 본문에 없음") in reasons
    assert ("V2", "이번 분석에서 읽은 페이지가 아님") in reasons
    assert ("V2", "인용이 10자 미만") in reasons
    assert any(rule == "V1" for rule, _ in reasons)


def test_trends_caps_at_three_newest(engine_signals):
    pages = {f"https://ex.example/{i}": {"text": f"회사 소식 번호 {i} 의 본문 문장입니다. 회사 이야기입니다.", "published_at": f"2026-1{i % 3}-0{i}"}
             for i in range(1, 6)}
    search = [{"title": str(i), "url": u, "snippet": ""} for i, u in enumerate(pages)]
    facts = [{"url": u, "summary": "요약", "quote": p["text"]} for u, p in pages.items()]
    p = replay(trends_pick={"urls": list(pages)}, trends={"facts": facts, "hypotheses": []})
    r = ai_trends(p, ReplayWebTools(search, pages), "회사", engine_signals, TODAY)
    dates = [f.published_at for f in r.value.facts]
    assert len(dates) == 3 and dates == sorted(dates, reverse=True)


def test_trends_date_gate_still_checks_facts(engine_signals):
    """기사를 먼저 거르더라도 V3는 사실마다 다시 본다."""
    draft = TrendsDraft.model_validate({"facts": [
        {"url": "https://a/old", "summary": "s", "quote": "오래된 기사의 본문 문장입니다."},
        {"url": "https://a/none", "summary": "s", "quote": "날짜가 없는 본문 문장입니다."},
    ]})
    pages = {"https://a/old": {"text": "오래된 기사의 본문 문장입니다.", "published_at": date(2025, 10, 1)},
             "https://a/none": {"text": "날짜가 없는 본문 문장입니다.", "published_at": None}}
    r = _check_trends(draft, pages, engine_signals, TODAY)
    assert r.value.facts == [] and [v.rule for v in r.violations] == ["V3", "V3"]


# ---------------- 정해 둔 사이트 → 전체 웹, 하루 재사용 (A48)

def _article(n: int, day: str = "2026-11-01") -> dict:
    return {"text": f"회사 소식 번호 {n} 의 본문 문장입니다. 이 회사는 새 제품을 냈습니다.", "published_at": day}


class _TwoStageWeb(ReplayWebTools):
    """정해 둔 사이트와 전체 웹의 검색 결과가 다르다."""

    def __init__(self, listed: list[str], whole: list[str], pages: dict) -> None:
        super().__init__([], pages)
        self.listed, self.whole = listed, whole

    def web_search(self, query, domains=None):
        super().web_search(query, domains)
        return [{"title": u, "url": u} for u in (self.listed if domains else self.whole)]


def _trends(*urls: str) -> dict:
    return {"facts": [{"url": u, "summary": "요약", "quote": _article(int(u[-1]))["text"]} for u in urls], "hypotheses": []}


def test_trends_falls_back_to_whole_web_when_few(engine_signals):
    web = _TwoStageWeb(["https://n/1", "https://n/9"], ["https://n/1", "https://w/2"],
                       {"https://n/1": _article(1), "https://n/9": _article(9, "2020-01-01"), "https://w/2": _article(2)})
    p = replay(trends_queries={"queries": ["기사용", "웹용"]},
               trends_pick=[{"urls": ["https://n/1", "https://n/9"]}, {"urls": ["https://w/2"]}],
               trends=_trends("https://n/1", "https://w/2"))
    r = ai_trends(p, web, "회사", engine_signals, TODAY)
    assert web.searches == ["기사용", "웹용"] and web.domains == [NEWS_SITES, None]
    assert web.fetched.count("https://n/1") == 1  # 이미 본 URL은 다시 고르지 않는다
    assert "https://n/1" not in p.calls[2]["user"]
    assert {f.url for f in r.value.facts} == {"https://n/1", "https://w/2"}


def test_trends_listed_search_failure_uses_whole_web(engine_signals):
    class Web(_TwoStageWeb):
        def web_search(self, query, domains=None):
            if domains:
                raise RuntimeError("막힌 사이트")
            return super().web_search(query, domains)

    web = Web([], ["https://w/2"], {"https://w/2": _article(2)})
    r = ai_trends(replay(trends_pick={"urls": ["https://w/2"]}, trends=_trends("https://w/2")), web, "회사",
                  engine_signals, TODAY)
    assert [f.url for f in r.value.facts] == ["https://w/2"]


def test_trends_nothing_found_skips_summary(engine_signals):
    web = _TwoStageWeb(["https://n/1"], [], {"https://n/1": _article(1, "2024-01-01")})
    p = replay(trends_pick={"urls": ["https://n/1"]})
    r = ai_trends(p, web, "회사", engine_signals, TODAY)
    assert "trends" not in p.tasks_called() and "찾지 못했습니다" in r.notices[0]


def test_trends_sends_at_most_three_articles(engine_signals):
    pages = {f"https://n/{i}": _article(i) for i in range(1, 6)}
    p = replay(trends_pick={"urls": list(pages)}, trends=_trends("https://n/1"))
    ai_trends(p, _TwoStageWeb(list(pages), [], pages), "회사", engine_signals, TODAY)
    assert p.calls[-1]["user"].count("### URL: ") == 3


def test_trends_old_page_age_is_not_listed(engine_signals):
    class Web(ReplayWebTools):
        def web_search(self, query, domains=None):
            return [{"title": "옛", "url": "https://n/1", "page_age": "April 30, 2024"},
                    {"title": "새", "url": "https://n/2", "page_age": "44 days ago"},
                    {"title": "모름", "url": "https://n/3", "page_age": "어제"}]

    pages = {f"https://n/{i}": _article(i) for i in (1, 2, 3)}
    p = replay(trends_pick={"urls": list(pages)}, trends=_trends("https://n/2"))
    web = Web([], pages)
    ai_trends(p, web, "회사", engine_signals, TODAY)
    assert "https://n/1" not in p.calls[1]["user"] and "2026-10-30" in p.calls[1]["user"]
    assert sorted(web.fetched) == ["https://n/2", "https://n/3"]


def test_trends_reuses_articles_for_same_company_same_day(engine_signals):
    cache = NewsCache()
    ai_trends(replay(), ReplayWebTools.from_fixture(HAPPY), "한빛AI", engine_signals, TODAY, cache=cache)
    web, p = ReplayWebTools.from_fixture(HAPPY), replay()
    r = ai_trends(p, web, " 한빛ai ", engine_signals, TODAY, cache=cache)
    assert web.searches == [] and web.fetched == [] and p.tasks_called() == ["trends"]
    assert [f.fact_id for f in r.value.facts] == ["T1", "T2"]
    # 다음 날과 다른 회사는 새로 찾는다
    for company, day in (("한빛AI", date(2026, 12, 14)), ("다른회사", TODAY)):
        web = ReplayWebTools.from_fixture(HAPPY)
        ai_trends(replay(), web, company, engine_signals, day, cache=cache)
        assert web.searches


def test_article_must_be_about_the_company(engine_signals):
    """검색이 이름이 비슷한 다른 회사의 기사를 돌려줘도 요약에 보내지 않는다."""
    assert is_about("가나(GANA)", "", "Gana는 오늘 … GANA 관계자는") and is_about("(주) 한빛 AI", "", "한빛AI가 … 한빛 AI는")
    assert not is_about("한빛AI", "한빛소프트 소식", "한빛소프트는 … 한빛소프트 관계자는") and not is_about("한빛AI", "", "여러 회사 중 한빛AI도 참가했다")
    assert is_about("한빛AI", "한빛AI, 새 제품 출시", "")
    web = _TwoStageWeb(["https://n/1"], [], {"https://n/1": _article(1)})
    p = replay(trends_pick={"urls": ["https://n/1"]})
    assert ai_trends(p, web, "회산", engine_signals, TODAY).value.facts == []
    assert "trends" not in p.tasks_called()


def test_parse_page_age():
    for text, want in (("490 days ago", date(2025, 8, 10)), ("1 week ago", date(2026, 12, 6)), ("3 hours ago", TODAY),
                       ("April 30, 2025", date(2025, 4, 30)), ("2025-04-30", date(2025, 4, 30)), ("어제", None), (None, None)):
        assert parse_page_age(text, TODAY) == want


def test_news_cache_is_bounded_and_skips_empty():
    cache = NewsCache(max_companies=2)
    cache.put("빈", TODAY, {})
    assert cache.get("빈", TODAY) is None
    for name in ("가", "나", "다"):
        cache.put(name, TODAY, {"https://n/1": _article(1)})
    assert cache.get("가", TODAY) is None and cache.get("다", TODAY)


def test_trends_without_web_tools(engine_signals):
    p = replay()
    r = ai_trends(p, None, "한빛AI", engine_signals, TODAY)
    assert r.value.facts == [] and p.calls == [] and r.notices


# ------------------------------------------------------------------ 폴백: 공급자 오류·예산

def test_provider_error_falls_back(posting, judgements, engine_signals):
    r = ai_name_signals(replay(name_signals={"__error__": "overloaded"}), posting, judgements, engine_signals,
                        score_fn=fake_score)
    assert r.value == engine_signals and "ProviderError" in r.notices[0]


def test_missing_fixture_key_falls_back(posting, engine_proposals, engine_signals):
    p = ReplayProvider({})
    r = ai_propose(p, engine_signals, [], [], engine_proposals)
    assert r.value == engine_proposals and "KeyError" in r.notices[0]


def test_budget_exceeded_mid_run(posting, judgements, engine_signals, materials, engine_diagnoses, engine_proposals):
    # 호출 1번 실제 비용 $0.012 (입력·출력 1000토큰, sonnet 단가). 사전 추정은 출력=max_tokens로 잡아
    # 더 크다(약 $0.02~0.03). 예산 $0.045면 두 번 돌고 세 번째(propose, max_tokens 3000)에서 막힌다.
    p = ReplayProvider(copy.deepcopy(HAPPY), budget_usd=0.045, fake_input_tokens=1000, fake_output_tokens=1000)
    r1 = ai_name_signals(p, posting, judgements, engine_signals, score_fn=fake_score)
    r2 = ai_diagnose(p, r1.value, posting, materials, engine_diagnoses)
    assert r1.used_ai and r2.used_ai
    cost_after_two = p.usage.cost_usd
    assert p.usage.llm_calls == 2 and cost_after_two > 0

    r3 = ai_propose(p, r1.value, r2.value, [], engine_proposals)
    assert r3.value == engine_proposals and not r3.used_ai
    assert r3.notices[0].startswith("비용 상한에 닿아")
    assert p.usage.budget_exhausted is True
    assert p.usage.llm_calls == 2 and p.usage.cost_usd == cost_after_two  # 막힌 호출은 비용 없음

    r4 = ai_trends(p, ReplayWebTools.from_fixture(HAPPY), "한빛AI", r1.value, TODAY)
    assert r4.value.facts == [] and r4.notices[0].startswith("비용 상한에 닿아")
    # 짧은 호출(검색어·URL 고르기)은 남은 예산으로 가능하지만, 큰 호출(사실 추출)은 막힌다
    assert p.tasks_called() == ["name_signals", "diagnose", "trends_queries", "trends_pick"]


# ------------------------------------------------------------------ 날조 인용 (A2 보강) · C3 되살리기

def test_scrub_quotes_keeps_real_and_short_quotes():
    from jdlens.ai.enrich import _scrub_quotes

    src = ["반복되는 장애를 해결하고, 자동화 스크립트로 만들어 표준화한 뒤"]
    text = "공고는 “반복되는   장애를 해결하고”를 강조하고 '짧은말'도 씁니다."
    assert _scrub_quotes(text, src, "(근거 문장 duties-2)") == (text, [])
    out, bad = _scrub_quotes("「매일 아침 배포 회의를 주도합니다」라고 합니다.", src, "(근거 문장 duties-2)")
    assert bad == ["매일 아침 배포 회의를 주도합니다"] and out == "(근거 문장 duties-2)라고 합니다."
    for q in ('"매일 아침 배포 회의를 주도"', "『매일 아침 배포 회의를 주도』", "«매일 아침 배포 회의를 주도»"):
        assert _scrub_quotes(q, src, "")[1], q


def test_name_signals_fabricated_quote_in_name(posting, judgements, engine_signals):
    resp = {"signals": [{"name": "“매주 고객사 현장 방문”", "sent_ids": ["duties-2", "preferred-1"]},
                        {"name": "Terraform", "sent_ids": ["preferred-2"]}]}
    r = ai_name_signals(replay(name_signals=resp), posting, judgements, engine_signals, score_fn=fake_score)
    assert r.value[0].name == "고유 신호 1" and "현장 방문" not in r.value[0].name
    assert [(v.rule, v.item_id) for v in r.violations] == [("V1", "AI신호1:“매주 고객사 현장 방문”")]


def test_name_signals_partial_engine_signal_restored(posting, judgements, engine_signals):
    """회귀 (C3): AI가 강한 엔진 신호의 문장을 빠뜨리면 빠진 고유 문장은 엔진 신호로 되살린다."""
    resp = {"signals": [{"name": "테라폼과 문서화", "sent_ids": ["preferred-2", "preferred-1"]}]}
    r = ai_name_signals(replay(name_signals=resp), posting, judgements, engine_signals, score_fn=fake_score)
    got = [(s.name, s.sent_ids, s.named_by, s.level) for s in r.value]
    assert got == [("장애·자동화·표준화", ["duties-2"], "engine", "strong"),
                   ("테라폼과 문서화", ["preferred-2", "preferred-1"], "ai", "medium")]
    assert [s.signal_id for s in r.value] == ["S1", "S2"]


def test_name_signals_drops_non_unique_ids_from_group(posting, judgements, engine_signals):
    """회귀 (V4): 고유 문장과 섞인 정보·공통 문장은 묶음에서 빠지고 점수에도 들어가지 않는다."""
    seen: list[list[str]] = []

    def spy(ids):
        seen.append(list(ids))
        return fake_score(ids)

    resp = {"signals": [{"name": "자동화 문화", "sent_ids": ["intro-1", "duties-2", "required-1", "etc-1"]}]}
    r = ai_name_signals(replay(name_signals=resp), posting, judgements, engine_signals, score_fn=spy)
    assert r.value[0].sent_ids == ["duties-2"] and seen[0] == ["duties-2"]


def test_diagnose_fabricated_quote_in_note(posting, engine_signals, materials, engine_diagnoses):
    resp = {"diagnoses": [
        {"signal_id": "S1", "verdict": "partial", "line_ids": [3],
         "note": "자료에 “Kubernetes 오퍼레이터를 직접 개발했습니다”라는 경험이 있습니다."},
        {"signal_id": "S2", "verdict": "missing", "line_ids": [],
         "note": "자료의 “장애 대응 기록을 위키에 정리했습니다”는 Terraform과 무관합니다."},
    ]}
    r = ai_diagnose(replay(diagnose=resp), engine_signals, posting, materials, engine_diagnoses)
    d1, d2 = r.value
    assert "오퍼레이터" not in d1.note and "근거 줄" not in d1.note and d1.note.endswith("요.")
    assert "위키에 정리했습니다" in d2.note  # 내 자료에 실제로 있는 인용은 둔다
    assert [(v.rule, v.item_id) for v in r.violations] == [("V5", "진단:S1")]


def _diagnose_one(posting, engine_signals, materials, engine_diagnoses, **kw):
    d = {"signal_id": "S1", "verdict": "partial", "line_ids": [3], "note": "자동화한 경험이 있습니다.", **kw}
    r = ai_diagnose(replay(diagnose={"diagnoses": [d]}), engine_signals, posting, materials, engine_diagnoses)
    return r.value[0], r


def test_fabricated_quote_drops_whole_sentence(posting, engine_signals, materials, engine_diagnoses):
    """인용만 지우면 '공고의 …와 비슷한'처럼 깨진 문장이 남는다 → 그 문장을 통째로 뺀다 (A47)."""
    d, r = _diagnose_one(posting, engine_signals, materials, engine_diagnoses,
                         note="자동화한 경험이 있습니다. 공고의 “온콜 로그를 한눈에 보는 도구”와 비슷한 경험이 있으면 좋습니다.",
                         gap="공고의 “온콜 로그를 한눈에 보는 도구”를 만들어 보세요. 줄어든 시간을 적어 보세요.")
    assert d.note == "자동화한 경험이 있습니다." and d.gap == "줄어든 시간을 적어 보세요."
    assert [v.item_id for v in r.violations] == ["진단:S1"]


def test_focus_must_be_part_of_note(posting, engine_signals, materials, engine_diagnoses):
    args = (posting, engine_signals, materials, engine_diagnoses)
    assert _diagnose_one(*args, focus="자동화한 경험")[0].focus == "자동화한 경험"
    for bad in ("없는 구절", "", "가" * 200):
        d, r = _diagnose_one(*args, focus=bad)
        assert d.focus == "" and d.judged_by == "ai" and not r.violations


def test_label_lines_are_not_ai_evidence(posting, engine_signals, engine_diagnoses):
    from jdlens.engine.materials import load_materials

    mats = load_materials("해결 과정\ngithub.com/someone\n재시작을 스크립트로 자동화했습니다")
    d, r = _diagnose_one(posting, engine_signals, mats, engine_diagnoses, line_ids=[1, 3, 2])
    assert d.line_ids == [3] and not r.violations
    d, r = _diagnose_one(posting, engine_signals, mats, engine_diagnoses, line_ids=[1, 2])
    assert d == engine_diagnoses[0] and [v.rule for v in r.violations] == ["V5"]


def test_propose_fabricated_quote_in_why(posting, engine_signals, engine_diagnoses, engine_proposals, facts):
    data = copy.deepcopy(HAPPY["propose"])
    data["proposals"][0]["why"] = "공고에 “주 3회 온콜 대응이 필수입니다”라고 적혀 있어 이 제안이 맞습니다."
    data["proposals"][0]["one_liner"] = "“가장 중요하게 생각합니다”를 증명하는 도구"
    r = ai_propose(replay(propose=data), engine_signals, engine_diagnoses, facts, engine_proposals,
                   posting=posting)
    p1 = r.value[0]
    assert "온콜" not in p1.why and "(근거 신호" in p1.why
    assert "가장 중요하게 생각합니다" in p1.one_liner  # 공고에 있는 인용은 그대로
    assert [v.rule for v in r.violations if "인용" in v.reason] == ["V1"]


def test_propose_fabricated_quote_in_deliverables_and_criteria(posting, engine_signals, engine_diagnoses,
                                                              engine_proposals, facts):
    """A33: 산출물·완료 기준 칸의 지어낸 인용도 지운다. 공고 인용·제안 제목 인용은 둔다."""
    data = copy.deepcopy(HAPPY["propose"])
    p0 = data["proposals"][0]
    p0["deliverables"] = ["“주 3회 온콜 대응이 필수입니다”를 보여 주는 대시보드", f"'{p0['title']}' 저장소"]
    p0["minimum"] = ["“주 3회 온콜 대응이 필수입니다”", "“가장 중요하게 생각합니다”에 맞춘 README"] + p0["minimum"][2:]
    r = ai_propose(replay(propose=data), engine_signals, engine_diagnoses, facts, engine_proposals,
                   posting=posting)
    p1 = r.value[0]
    assert not any("온콜" in x for x in p1.deliverables + p1.minimum)
    assert p1.deliverables[1] == f"'{p0['title']}' 저장소"  # 제안 자신의 제목
    assert "가장 중요하게 생각합니다" in p1.minimum[1]  # 공고에 있는 인용
    assert p1.minimum[0].startswith("(근거 신호") and len(p1.minimum) == len(p0["minimum"])
    assert [v.rule for v in r.violations if "인용" in v.reason] == ["V1"]


def test_chat_fabricated_quote_replaced_or_engine(posting):
    engine = ChatAnswer(question="q", answer="엔진 답", sent_ids=["duties-2"], found=True)
    resp = {"answer": "공고에 “연봉은 1억 원부터 시작합니다”라고 나와 있어요.", "sent_ids": ["duties-2"], "found": True}
    r = ai_chat(replay(chat=resp), "연봉?", posting, ["duties-2"], engine)
    assert r.used_ai and "1억" not in r.value.answer and "(근거 문장 duties-2)" in r.value.answer
    assert r.violations[0].rule == "V1" and r.violations[0].item_id == "대화"
    only = {"answer": "“연봉은 1억 원부터 시작합니다”", "sent_ids": ["duties-2"], "found": True}
    r2 = ai_chat(replay(chat=only), "연봉?", posting, ["duties-2"], engine)
    assert r2.value is engine and r2.violations[0].rule == "V1"


def test_trends_listing_uses_page_age(engine_signals):
    from jdlens.ai.enrich import _result_line

    line = _result_line("https://a/1", {"title": "t", "page_age": "2026-11-02"})
    assert line == "- https://a/1 | t | 2026-11-02 | "


def test_name_signals_carries_meaning_and_action(posting, judgements, engine_signals):
    data = copy.deepcopy(HAPPY["name_signals"])
    data["signals"][0]["meaning"] = "장애를 구조로 막는 사람을 찾아요."
    data["signals"][0]["action"] = "자동화로 재발을 줄인 사례를 숫자와 함께 적으세요."
    r = ai_name_signals(replay(name_signals=data), posting, judgements, engine_signals, score_fn=fake_score)
    assert r.value[0].meaning.startswith("장애를") and r.value[0].action.startswith("자동화로")
    assert not r.violations


def test_name_signals_meaning_drops_fake_quote(posting, judgements, engine_signals):
    data = copy.deepcopy(HAPPY["name_signals"])
    data["signals"][0]["meaning"] = "공고가 “공고에 전혀 없는 아주 긴 인용 문장”이라고 해요."
    r = ai_name_signals(replay(name_signals=data), posting, judgements, engine_signals, score_fn=fake_score)
    assert "전혀 없는" not in r.value[0].meaning
    assert any(v.rule == "V1" for v in r.violations)
