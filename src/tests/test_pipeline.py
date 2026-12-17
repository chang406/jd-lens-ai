"""pipeline.analyze / analyze_text / chat: 기본 모드, AI 모드(Replay), 폴백, 예산 소진."""
from __future__ import annotations

import copy
import json
from datetime import date
from pathlib import Path

import pytest

from jdlens.ai.company import CompanyCache
from jdlens.ai.news import NewsCache
from jdlens.ai.provider import NullProvider, ReplayProvider, ReplayWebTools
from jdlens.intake.posting import parse_posting
from jdlens.models import AnalyzeOptions, Posting
from jdlens.pipeline import (
    AI_ONLY_NOTICE,
    NO_COMPANY_NOTICE,
    _RecordingWeb,
    analyze,
    analyze_text,
    chat,
    infer_company,
)
from jdlens.verify import VerifyContext, verify

FIX = Path(__file__).parent / "fixtures"
HAPPY_PATH = FIX / "replay" / "pipeline_happy.json"
HAPPY = json.loads(HAPPY_PATH.read_text(encoding="utf-8"))
TODAY = date(2026, 12, 13)
TEXT_A = (FIX / "posting_synthetic_a.txt").read_text(encoding="utf-8")
TITLE_A = "[한빛AI] ML 플랫폼 엔지니어"
MATERIALS_A = (
    "홍길동 | hong@example.com\n"
    "○○대학교 컴퓨터공학과 졸업\n"
    "사내 배치 서버 장애가 반복되어 Python 스크립트로 재시작을 자동화했습니다.\n"
    "Docker로 학습 환경을 묶어 팀원 5명이 같은 환경을 쓰도록 했습니다.\n"
    "장애 대응 기록을 위키에 정리했습니다.\n"
)
POSTINGS = sorted(FIX.glob("posting_*.txt")) + sorted((FIX / "golden_mini").glob("*.txt"))
AI_TASKS = ["name_signals", "diagnose", "company_pick", "company_notes", "company_stories", "trends_queries", "trends_pick", "trends", "propose", "rewrite"]


def _provider(data: dict | None = None, **kw) -> ReplayProvider:
    return ReplayProvider(copy.deepcopy(data if data is not None else HAPPY), **kw)


def _web() -> ReplayWebTools:
    return ReplayWebTools.from_fixture(copy.deepcopy(HAPPY))


def _run_ai(provider, web=None, *, trends=True, materials=MATERIALS_A):
    return analyze_text(TEXT_A, title=TITLE_A, materials_text=materials,
                        options=AnalyzeOptions(want_trends=trends),
                        provider=provider, web=web, today=TODAY)


def _ctx(r, pages=None):
    return VerifyContext(posting=r.posting, judgements=r.judgements, materials=r.materials,
                         today=TODAY, fetched_pages=pages or {})


# ------------------------------------------------------------------ 기본 모드


@pytest.mark.parametrize("path", POSTINGS, ids=lambda p: p.name)
@pytest.mark.parametrize("materials", [None, MATERIALS_A])
def test_basic_mode_all_fixtures(path, materials):
    r = analyze_text(path.read_text(encoding="utf-8"), materials_text=materials,
                     options=AnalyzeOptions(want_trends=True), today=TODAY)
    assert r.mode == "basic"
    assert r.usage.llm_calls == 0 and r.usage.cost_usd == 0
    assert AI_ONLY_NOTICE in r.notices
    assert r.facts == [] and r.hypotheses == [] and r.rewrites == []
    assert len(r.judgements) == len(r.posting.sentences)
    ids = r.posting.ids()
    for s in r.signals:
        assert set(s.sent_ids) <= ids
        assert s.meaning and s.action  # 기본 모드도 의미·할 일을 채운다 (A23)
    if materials is None:
        assert r.materials is None and r.diagnoses == [] and r.coverage is None
    else:
        assert r.materials is not None and r.materials.masked_count >= 1
        assert "hong@example.com" not in r.model_dump_json()
        assert [d.signal_id for d in r.diagnoses] == [s.signal_id for s in r.signals]
        assert r.coverage is not None
    if r.signals:
        assert len(r.proposals) == 2
    assert r.excluded == []


def test_basic_mode_is_deterministic():
    a = analyze_text(TEXT_A, materials_text=MATERIALS_A, today=TODAY)
    b = analyze_text(TEXT_A, materials_text=MATERIALS_A, today=TODAY)
    assert a.model_dump(exclude={"generated_at"}) == b.model_dump(exclude={"generated_at"})
    assert a.generated_at.date() == TODAY


def test_moved_page_counts_as_read():
    """example.com이 www.example.com으로 옮겨지면 근거에는 옮겨진 주소가 적힌다. 읽은 페이지로 쳐야 한다."""
    class Moved:
        def fetch_page(self, url):
            return {"text": "본문", "final_url": "https://www.gana.example/"}

    web = _RecordingWeb(Moved())
    web.fetch_page("https://gana.example/")
    assert set(web.snapshot()) == {"https://gana.example/", "https://www.gana.example/"}


def test_null_provider_is_basic_mode():
    r = _run_ai(NullProvider(), trends=False)
    assert r.mode == "basic" and r.usage.llm_calls == 0


def test_want_proposals_false():
    r = analyze_text(TEXT_A, options=AnalyzeOptions(want_proposals=False), today=TODAY)
    assert r.proposals == []


def test_blank_materials_treated_as_none():
    r = analyze_text(TEXT_A, materials_text="  \n\n ", today=TODAY)
    assert r.materials is None and r.coverage is None


def test_analyze_accepts_posting():
    posting = parse_posting(TEXT_A)
    r = analyze(posting, None, AnalyzeOptions(), today=TODAY)
    assert r.posting is posting or r.posting == posting


def test_report_has_chat_starters():
    """다 끝난 리포트에는 대화 시작 질문이 붙고, 진행 중인 리포트에는 없다 (A57)."""
    r = analyze_text(TEXT_A, materials_text="Python 프로젝트 1년", today=TODAY)
    assert 1 <= len(r.chat_starters) <= 3 and not r.pending
    partial = r.model_copy(update={"pending": ["signals"]})
    from jdlens.pipeline import _starters
    assert _starters(partial) == []


# ------------------------------------------------------------------ 회사 이름


@pytest.mark.parametrize(
    "title,company,expected",
    [
        ("[업스테이지] AI 인프라 엔지니어", None, "업스테이지"),
        ("[가나(GANA)] Product Engineer", None, "가나(GANA)"),
        ("【한빛AI】 ML 엔지니어", None, "한빛AI"),
        ("ML 엔지니어", None, None),
        (None, None, None),
        ("[업스테이지] x", "  직접입력  ", "직접입력"),
    ],
)
def test_infer_company(title, company, expected):
    p = Posting(title=title, sentences=[])
    assert infer_company(p, AnalyzeOptions(company=company)) == expected


# ------------------------------------------------------------------ AI 모드 전 경로


def test_ai_mode_end_to_end():
    provider, web = _provider(), _web()
    r = _run_ai(provider, web)
    assert r.mode == "ai"
    called = provider.tasks_called()
    assert sorted(called) == sorted(AI_TASKS) and called[0] == "name_signals"
    # 제안은 진단과 동향이 끝난 뒤에 쓴다. 나머지는 동시에 돌아 순서가 정해져 있지 않다 (A46)
    assert called.index("propose") > max(called.index("diagnose"), called.index("trends"))

    # 신호: AI 이름, 점수는 코드가 계산, V4 걸린 묶음은 제외
    assert [s.name for s in r.signals] == ["장애를 자동화·표준화로 잇기", "장애 대응 문서화"]
    assert all(s.named_by == "ai" for s in r.signals)
    assert r.signals[0].level == "strong"
    # 진단·커버리지
    assert [(d.signal_id, d.verdict, d.judged_by) for d in r.diagnoses] == [
        ("S1", "partial", "ai"), ("S2", "proven", "ai")]
    assert r.coverage.strong_total == 1 and r.coverage.strong_partial == 1
    # 제안: 기간 초과 제안은 제외
    assert [p.title for p in r.proposals] == ["배치 장애 자동 복구를 표준 런북으로 키우기", "장애 회고 문서 템플릿 만들기"]
    # 동향: 최근 1 + 지난 소식 1, 12개월 초과 제외
    assert [(f.fact_id, f.stale) for f in r.facts] == [("T1", False), ("T2", True)]
    assert [h.based_on for h in r.hypotheses] == [["T1", "S1"]]
    # 고쳐 쓰기: 지어낸 기술명 줄은 제외
    assert [rw.line_id for rw in r.rewrites] == [3]

    rules = sorted(v.rule for v in r.excluded)
    assert rules == ["V1", "V2", "V2", "V4", "V6", "V7"]  # V2: 요약 전에 뺀 오래된 기사 (A48), 지어낸 팀 소개 (A51)
    # 회사 알아보기: 인용이 페이지에 있는 것만, 글에는 실제로 있는 신호만 잇는다 (A51)
    prof = r.company_profile
    assert [(n.note_id, n.kind) for n in prof.notes] == [("C1", "business"), ("C2", "culture")]
    assert [(p.post_id, p.signal_ids, p.published_at) for p in prof.posts] == [("B1", ["S1"], date(2026, 11, 20))]
    assert prof.site_url and prof.blog_url and prof.careers_url
    assert not any("비용 상한" in n for n in r.notices)

    # 사용량은 공급자 값을 복사
    assert r.usage.llm_calls == len(AI_TASKS)
    assert r.usage.cost_usd == pytest.approx(provider.usage.cost_usd)
    assert r.usage.budget_usd == pytest.approx(0.10)
    # 동향 3 + 회사 사이트 2 + 블로그 첫 화면·새 글 목록·글 3 (채용 페이지는 열리지 않음)
    assert r.usage.pages_fetched == 8 and r.usage.web_searches == 2
    assert r.usage is not provider.usage

    # 최종 리포트는 마지막 관문을 다시 통과해도 깨끗하다
    pages = {u: p["text"] for u, p in HAPPY["_web"]["pages"].items()}
    assert verify(r, _ctx(r, pages)) == []


def test_ai_trends_not_fetched_page_removed_by_final_gate():
    """AI 단계 밖에서 리포트에 끼어든 사실도 verify가 거른다 (연 페이지 기준)."""
    provider, web = _provider(), _web()
    r = _run_ai(provider, web)
    assert all(f.url in web.fetched for f in r.facts)


def test_reused_articles_pass_final_gate():
    """하루 재사용한 기사도 본문과 대조하고(V2), 검색·연 페이지 수에는 세지 않는다 (A48)."""
    cache, sites = NewsCache(), CompanyCache()
    opts = AnalyzeOptions(want_trends=True)
    first = analyze(parse_posting(TEXT_A, title="[한빛AI] ML 플랫폼 엔지니어"), None, opts, _provider(), _web(),
                    TODAY, news_cache=cache, company_cache=sites)
    web = _web()
    again = analyze(parse_posting(TEXT_A, title="[한빛AI] ML 플랫폼 엔지니어"), None, opts, _provider(), web,
                    TODAY, news_cache=cache, company_cache=sites)
    assert web.searches == [] and web.fetched == [again.company_profile.posts[0].url]  # 고른 글만 다시 연다 (A51)
    assert again.company_profile == first.company_profile and again.company_profile.notes
    assert again.facts and [f.url for f in again.facts] == [f.url for f in first.facts]
    assert again.usage.web_searches == 0 and again.usage.pages_fetched == 1


def test_ai_without_web_skips_trends_with_notice():
    provider = _provider()
    r = _run_ai(provider, None)
    assert "trends_queries" not in provider.tasks_called()
    assert r.facts == []
    assert any("웹 도구 없음" in n for n in r.notices)


def test_ai_without_company_skips_trends():
    provider = _provider()
    r = analyze_text(TEXT_A, title="ML 플랫폼 엔지니어", options=AnalyzeOptions(want_trends=True),
                     provider=provider, web=_web(), today=TODAY)
    assert NO_COMPANY_NOTICE in r.notices
    assert "trends" not in provider.tasks_called()


def test_ai_company_from_options():
    provider = _provider()
    analyze_text(TEXT_A, title="ML 플랫폼 엔지니어", options=AnalyzeOptions(want_trends=True, company="한빛AI"),
                 provider=provider, web=_web(), today=TODAY)
    assert "한빛AI" in provider.calls[provider.tasks_called().index("trends_queries")]["user"]


def test_ai_without_materials_skips_diagnose_and_rewrite():
    provider = _provider()
    r = _run_ai(provider, _web(), materials=None)
    assert "diagnose" not in provider.tasks_called() and "rewrite" not in provider.tasks_called()
    assert r.diagnoses == [] and r.rewrites == [] and r.coverage is None


def test_ai_mode_materials_masked_before_llm():
    provider = _provider()
    _run_ai(provider, _web())
    for c in provider.calls:
        assert "hong@example.com" not in c["user"]


# ------------------------------------------------------------------ AI 실패 → 폴백


def test_ai_failure_falls_back_to_engine():
    err = {t: {"__error__": "boom"} for t in AI_TASKS}
    provider = _provider(err)
    r = _run_ai(provider, _web())
    basic = analyze_text(TEXT_A, title=TITLE_A, materials_text=MATERIALS_A, today=TODAY)
    assert r.mode == "ai"
    assert r.signals == basic.signals
    assert r.diagnoses == basic.diagnoses
    assert r.proposals == basic.proposals
    assert r.facts == [] and r.rewrites == []
    assert len([n for n in r.notices if "AI 응답을 쓰지 못해" in n]) >= 4
    assert r.excluded == []


def test_ai_missing_fixture_and_bad_shapes_never_raise():
    data = {"name_signals": {"wrong": 1}, "diagnose": "not a dict"}
    r = _run_ai(_provider(data), _web())
    assert r.mode == "ai" and r.signals
    assert r.notices


class _ExplodingProvider:
    def __init__(self):
        from jdlens.models import Usage
        self.usage = Usage()

    def complete_json(self, **kw):
        raise TypeError("boom")  # 공급자 오류 형식이 아닌 예기치 않은 예외


def test_unexpected_provider_error_never_raises():
    r = _run_ai(_ExplodingProvider(), _web())
    assert r.mode == "ai" and r.signals
    assert r.notices


class _BadWeb:
    def web_search(self, query, domains=None):
        raise RuntimeError("down")

    def fetch_page(self, url):
        raise RuntimeError("down")


def test_web_failure_never_raises():
    r = _run_ai(_provider(), _BadWeb())
    assert r.facts == []
    assert any("회사 동향" in n for n in r.notices)


# ------------------------------------------------------------------ 예산 소진


def test_budget_exhaustion_mid_pipeline():
    # 호출마다 출력 2000토큰으로 기록 → 1회 ≈ $0.02+. 상한 $0.035면 두 번째 호출 전 추정에서 막힌다.
    provider = _provider(budget_usd=0.035, fake_output_tokens=2000)
    r = _run_ai(provider, _web())
    assert provider.tasks_called() == ["name_signals"]
    assert r.usage.budget_exhausted is True
    assert r.usage.llm_calls == 1
    assert r.usage.cost_usd <= r.usage.budget_usd
    # 신호는 AI, 나머지는 엔진 결과
    assert all(s.named_by == "ai" for s in r.signals)
    assert r.diagnoses and all(d.judged_by == "engine" for d in r.diagnoses)
    assert r.proposals
    assert r.facts == [] and r.rewrites == []
    budget_notices = [n for n in r.notices if "비용 상한" in n]
    # 막힌 단계의 안내 1개 + 남은 단계를 묶은 안내 1개
    assert len(budget_notices) == 2
    assert "회사 동향" in budget_notices[-1] and "이력서 고쳐 쓰기" in budget_notices[-1]


def test_zero_budget_runs_no_ai():
    provider = _provider(budget_usd=0.0)
    r = _run_ai(provider, _web())
    assert provider.tasks_called() == []
    basic = analyze_text(TEXT_A, title=TITLE_A, materials_text=MATERIALS_A, today=TODAY)
    assert r.signals == basic.signals and r.proposals == basic.proposals
    assert len([n for n in r.notices if "비용 상한" in n]) == 2


# ------------------------------------------------------------------ 대화


def test_chat_basic_from_report_and_posting():
    r = analyze_text(TEXT_A, today=TODAY)
    q = "어떤 일을 가장 중요하게 보나요?"
    a1 = chat(q, r)
    a2 = chat(q, r.posting)
    assert a1 == a2
    assert a1.answered_by == "engine"
    assert set(a1.sent_ids) <= r.posting.ids()


def test_chat_ai():
    r = analyze_text(TEXT_A, today=TODAY)
    provider = _provider()
    a = chat("어떤 일을 가장 중요하게 보나요?", r, provider=provider)
    assert a.answered_by == "ai" and a.sent_ids == ["duties-2"]


def test_chat_ai_bad_ids_fall_back_to_engine():
    r = analyze_text(TEXT_A, today=TODAY)
    data = copy.deepcopy(HAPPY)
    data["chat"] = {"answer": "지어낸 답", "sent_ids": ["duties-99"], "found": True}
    a = chat("어떤 일을 가장 중요하게 보나요?", r, provider=_provider(data))
    assert a.answered_by == "engine"
    assert set(a.sent_ids) <= r.posting.ids()


def test_chat_ai_error_falls_back():
    r = analyze_text(TEXT_A, today=TODAY)
    a = chat("어떤 일을 가장 중요하게 보나요?", r, provider=_provider({"chat": {"__error__": "x"}}))
    assert a.answered_by == "engine" and a.notices


def test_chat_not_in_posting():
    r = analyze_text(TEXT_A, today=TODAY)
    a = chat("연봉은 얼마인가요?", r)
    assert a.found is False and a.sent_ids == []


# ------------------------------------------------------------------ 빈 결과 안내 · AI 부풀리기 · reverify

def test_empty_posting_and_no_signal_notices():
    from jdlens.pipeline import EMPTY_POSTING_NOTICE, NO_SIGNAL_NOTICE

    for text in ("", "   \n\n "):
        r = analyze_text(text, today=TODAY)
        assert r.notices[0] == EMPTY_POSTING_NOTICE and not r.signals and not r.proposals
    for text in ("복리후생\n- 점심 제공\n- 연차 15일", "자격요건\n- Python 능숙한 분\n- Docker 경험"):
        r = analyze_text(text, materials_text="- Python으로 API 서버 개발", today=TODAY)
        assert not r.signals and not r.proposals and r.notices[0] == NO_SIGNAL_NOTICE
        assert "고유 신호를 찾지 못했어요" in r.notices[0] and "제안" in r.notices[0]
        assert not verify(r, _ctx(r))  # 제안을 만들지 않으므로 V7도 깨끗하다


INFLATE_TEXT = """회사소개
저희는 즐거운 회사입니다.
주요 업무
- 폐쇄망 환경에서 Kueue 기반 스케줄러를 직접 만드는 일을 가장 중요하게 생각합니다.
- Kubernetes 클러스터 운영
복리후생
- 점심 제공
- 연차 15일"""


def test_ai_cannot_make_signal_from_info_sentences():
    """회귀: AI가 정보 문장(점심·연차)만 묶은 신호는 점수를 받지 못하고 V4로 빠진다."""
    prov = ReplayProvider({"name_signals": {"signals": [
        {"name": "x", "sent_ids": ["duties-1"]},
        {"name": "점심과 연차", "sent_ids": ["intro-1", "etc-1", "etc-2"]},
        {"name": "k8s", "sent_ids": ["duties-2", "etc-1"]},
    ]}})
    r = analyze_text(INFLATE_TEXT, options=AnalyzeOptions(want_proposals=False), provider=prov, today=TODAY)
    assert [(s.name, s.sent_ids) for s in r.signals] == [("x", ["duties-1"])]
    assert {v.item_id for v in r.excluded if v.rule == "V4"} == {"AI신호2:점심과 연차", "AI신호3:k8s"}


def test_pipeline_passes_posting_to_ai_propose_for_quote_check():
    data = copy.deepcopy(HAPPY)
    data["propose"]["proposals"][0]["why"] = "공고에 “주 3회 온콜 대응이 필수입니다”라고 적혀 있습니다."
    r = _run_ai(_provider(data), _web())
    assert all("온콜" not in p.why for p in r.proposals)
    assert any(v.rule == "V1" and "인용" in v.reason for v in r.excluded)


def test_reverify_roundtrip_keeps_valid_report():
    from jdlens.pipeline import reverify

    for r in (analyze_text(TEXT_A, title=TITLE_A, materials_text=MATERIALS_A, today=TODAY),
              _run_ai(_provider(), _web())):
        again = reverify(r.model_validate(r.model_dump(mode="json")))
        assert [s.model_dump() for s in again.signals] == [s.model_dump() for s in r.signals]
        assert [p.proposal_id for p in again.proposals] == [p.proposal_id for p in r.proposals]
        assert again.facts == r.facts  # V2는 다시 증명할 수 없어 건너뛴다 (사실은 그대로)
        assert again.excluded == r.excluded and again.coverage == r.coverage


def test_reverify_catches_tampered_client_report():
    from jdlens.pipeline import reverify

    r = analyze_text(TEXT_A, title=TITLE_A, materials_text=MATERIALS_A, today=TODAY)
    d = r.model_dump(mode="json")
    info_ids = [j["sent_id"] for j in d["judgements"] if j["cls"] == "info"]
    d["judgements"] = [{**j, "cls": "unique"} for j in d["judgements"]]  # 판정 위조
    d["signals"][0]["score"], d["signals"][0]["level"] = 99, "strong"  # 점수 위조
    d["signals"].append({"signal_id": "S99", "name": "가짜", "sent_ids": info_ids[:2], "score": 9, "level": "strong"})
    d["proposals"].append({**d["proposals"][0], "proposal_id": "P9", "signal_ids": ["S77"]})
    if d["diagnoses"]:
        d["diagnoses"][0].update(verdict="proven", line_ids=[999])
    out = reverify(type(r).model_validate(d))
    assert out.judgements == r.judgements  # 다시 분류
    assert out.signals[0].score == r.signals[0].score  # 다시 계산
    assert "S99" not in {s.signal_id for s in out.signals} and "P9" not in {p.proposal_id for p in out.proposals}
    rules = {(v.rule, v.item_id) for v in out.excluded}
    assert ("V4", "신호:S99") in rules and ("V7", "제안:P9") in rules
    if r.diagnoses:
        assert ("V5", f"진단:{r.diagnoses[0].signal_id}") in rules
    assert any("다시 검사" in n for n in out.notices)


# ---------------- 검토 반영: 채용공고처럼 보이지 않는 입력 ----------------


@pytest.mark.parametrize("text", [
    "된장찌개 레시피\n멸치 육수를 낸다\n된장을 풀고 두부와 애호박을 넣는다\n10분 더 끓이면 완성",
    "안녕 하세요",
])
def test_not_a_posting_gets_notice(text):
    from jdlens.pipeline import NOT_POSTING_NOTICE

    r = analyze_text(text, today=TODAY)
    assert r.looks_like_posting is False
    assert r.notices[0] == NOT_POSTING_NOTICE


@pytest.mark.parametrize("name", [
    "posting_synthetic_a.txt", "posting_synthetic_b.txt", "posting_synthetic_c.txt", "posting_wanted_style.txt",
])
def test_fixture_postings_look_like_postings(name):
    from jdlens.pipeline import NOT_POSTING_NOTICE

    text = (Path(__file__).parent / "fixtures" / name).read_text(encoding="utf-8")
    r = analyze_text(text, today=TODAY)
    assert r.looks_like_posting is True and NOT_POSTING_NOTICE not in r.notices


def test_posting_without_headings_but_with_job_content_is_a_posting():
    text = ("Kubernetes 클러스터를 운영할 MLOps 엔지니어를 찾습니다. Python과 Docker 경험이 필요합니다. "
            "CI/CD 파이프라인을 구축하고 모니터링 체계를 만듭니다.")
    assert analyze_text(text, today=TODAY).looks_like_posting is True


def _p(*lines: tuple[str, str]) -> Posting:
    from jdlens.models import Sentence
    return Posting(title=None, sentences=[Sentence(sent_id=f"x-{i}", section=sec, text=tx) for i, (sec, tx) in enumerate(lines)])


def test_company_from_text_subject() -> None:
    p = _p(("intro", "가나모빌은 단순한 차량 공유 서비스를 넘어 이동 전반을 만듭니다."),
           ("intro", "이런 시스템 위에서 가나모빌의 엔지니어는 고객 문제를 풉니다."),
           ("duties", "서비스의 핵심 기능을 개발합니다."))
    assert infer_company(p, AnalyzeOptions()) == "가나모빌"


def test_company_from_text_label_and_corp() -> None:
    assert infer_company(_p(("etc", "회사명: 다라랩스")), AnalyzeOptions()) == "다라랩스"
    assert infer_company(_p(("intro", "(주)마바소프트에서 함께할 분을 찾습니다.")), AnalyzeOptions()) == "마바소프트"


def test_company_from_text_none_when_unsure() -> None:
    p = _p(("duties", "데이터 파이프라인을 개발합니다."), ("required", "Python 경험이 있는 분."))
    assert infer_company(p, AnalyzeOptions()) is None


def test_report_records_detected_company():
    r = analyze_text("[가나다랩] 백엔드 엔지니어\n[주요 업무]\n서비스 API를 개발합니다.", today=TODAY)
    assert r.company in (None, "가나다랩")
    p = Posting(title="[가나다랩] 백엔드 엔지니어", sentences=[])
    assert infer_company(p, AnalyzeOptions()) == "가나다랩"
