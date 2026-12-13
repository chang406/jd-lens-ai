"""F9 검증 하네스 (verify.py): V1~V7 통과·실패, apply의 연쇄 정리, 엔진 리포트는 위반 0건."""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pytest

from jdlens.models import (
    AnalyzeOptions,
    ChatAnswer,
    Coverage,
    Diagnosis,
    Fact,
    Hypothesis,
    MaterialLine,
    Materials,
    Posting,
    Proposal,
    Report,
    Rewrite,
    Sentence,
    SentenceJudgement,
    Signal,
)
from jdlens.pipeline import analyze_text
from jdlens.verify import VerifyContext, apply, verify, verify_chat

FIX = Path(__file__).parent / "fixtures"
TODAY = date(2026, 12, 13)
URL = "https://blog.example/post"
PAGE = "기술 블로그\nML 플랫폼팀은 지난달 GPU 작업 스케줄러를\n사내 표준으로 전환했습니다."

SENTS = [
    ("intro-1", "intro", "한빛AI ML 플랫폼팀은 연구자를 돕는 팀입니다.", "info"),
    ("duties-1", "duties", "반복되는 장애를 자동화로 해결하는 것을 가장 중요하게 생각합니다.", "unique"),
    ("required-1", "required", "Python 개발 경험", "common"),
    ("required-2", "required", "Docker 사용 경험", "common"),
    ("preferred-1", "preferred", "장애 대응 과정을 문서로 남겨 본 경험", "unique"),
]
LINES = ["홍길동", "배치 장애를 Python 스크립트로 자동 재시작했습니다.", "장애 기록을 위키에 정리했습니다."]


def _posting() -> Posting:
    return Posting(sentences=[Sentence(sent_id=i, section=s, text=t) for i, s, t, _ in SENTS])


def _judgements() -> list[SentenceJudgement]:
    return [SentenceJudgement(sent_id=i, cls=c, reason="t") for i, _, _, c in SENTS]


def _materials() -> Materials:
    return Materials(lines=[MaterialLine(line_id=n, text=t) for n, t in enumerate(LINES, 1)])


def _proposal(pid: str = "P1", **kw) -> Proposal:
    base = dict(proposal_id=pid, kind="new", title="t", one_liner="o", why="w", signal_ids=["S1"],
                deliverables=["d"], minimum=["a", "b"], extension=["c"])
    base.update(kw)
    return Proposal(**base)


@pytest.fixture
def ctx() -> VerifyContext:
    return VerifyContext(posting=_posting(), judgements=_judgements(), materials=_materials(),
                         today=TODAY, fetched_pages={URL: PAGE})


@pytest.fixture
def report() -> Report:
    """모든 규칙을 통과하는 리포트."""
    return Report(
        mode="ai",
        generated_at=datetime(2026, 12, 13, 12, 0),
        posting=_posting(),
        judgements=_judgements(),
        signals=[
            Signal(signal_id="S1", name="장애 자동화", sent_ids=["duties-1"], score=7, level="strong"),
            Signal(signal_id="S2", name="장애 문서화", sent_ids=["preferred-1", "required-1"], score=3, level="medium"),
        ],
        materials=_materials(),
        diagnoses=[
            Diagnosis(signal_id="S1", verdict="proven", line_ids=[2]),
            Diagnosis(signal_id="S2", verdict="missing"),
        ],
        coverage=Coverage(strong_total=1, strong_proven=1, strong_partial=0),
        proposals=[_proposal("P1", fact_ids=["T1"]), _proposal("P2", signal_ids=["S2"])],
        rewrites=[Rewrite(line_id=2, after="배치 장애를 Python 스크립트로 자동 재시작해 [채워 넣기: 시간]을 줄였습니다.",
                          signal_ids=["S1"])],
        facts=[Fact(fact_id="T1", summary="s", url=URL, published_at=date(2026, 11, 20),
                    quote="ML 플랫폼팀은 지난달 GPU 작업 스케줄러를 사내 표준으로 전환했습니다.")],
        hypotheses=[Hypothesis(hypothesis_id="H1", text="h", based_on=["T1", "S1"])],
    )


def _rules(vs) -> list[tuple[str, str]]:
    return [(v.rule, v.item_id) for v in vs]


def test_valid_report_passes(report, ctx):
    assert verify(report, ctx) == []
    assert apply(report, []) is report


# ------------------------------------------------------------------ V1


def test_v1_signal_unknown_sent_id(report, ctx):
    report.signals[0].sent_ids = ["duties-1", "duties-99"]
    assert ("V1", "신호:S1") in _rules(verify(report, ctx))


def test_v1_chat(ctx):
    ok = ChatAnswer(question="q", answer="a", sent_ids=["duties-1"], found=True)
    assert verify_chat(ok, ctx.posting) == []
    assert verify_chat(ChatAnswer(question="q", answer="a", found=False), ctx.posting) == []
    bad = ChatAnswer(question="q", answer="a", sent_ids=["x-1"], found=True)
    assert [v.rule for v in verify_chat(bad, ctx.posting)] == ["V1"]
    no_ids = ChatAnswer(question="q", answer="a", sent_ids=[], found=True)
    assert [v.rule for v in verify_chat(no_ids, ctx.posting)] == ["V1"]


def test_v1_hypothesis_unknown_base(report, ctx):
    report.hypotheses.append(Hypothesis(hypothesis_id="H2", text="h", based_on=["T9"]))
    assert _rules(verify(report, ctx)) == [("V1", "가설:H2")]


# ------------------------------------------------------------------ V2 / V3


def test_v2_url_not_fetched(report, ctx):
    report.facts[0].url = "https://elsewhere.example/"
    assert _rules(verify(report, ctx)) == [("V2", "동향:T1")]


def test_v2_quote_not_on_page(report, ctx):
    report.facts[0].quote = "ML 플랫폼팀은 스케줄러를 버렸습니다."
    assert _rules(verify(report, ctx)) == [("V2", "동향:T1")]


def test_v2_quote_too_short(report, ctx):
    report.facts[0].quote = "기술 블로그"
    assert [v.reason for v in verify(report, ctx)] == ["인용이 10자 미만"]


def test_v2_whitespace_normalized(report, ctx):
    report.facts[0].quote = "GPU 작업 스케줄러를   사내   표준으로"
    assert verify(report, ctx) == []


def test_v3_older_than_12_months(report, ctx):
    report.facts[0].published_at = date(2025, 12, 1)
    vs = verify(report, ctx)
    assert _rules(vs) == [("V3", "동향:T1")] and "12개월" in vs[0].reason


def test_v3_stale_flag(report, ctx):
    report.facts[0].published_at = date(2026, 5, 1)  # 6개월 초과
    assert _rules(verify(report, ctx)) == [("V3", "동향:T1")]
    report.facts[0].stale = True
    assert verify(report, ctx) == []
    report.facts[0].published_at = date(2026, 11, 1)  # 최근인데 stale=True
    assert _rules(verify(report, ctx)) == [("V3", "동향:T1")]


def test_v3_future_date(report, ctx):
    report.facts[0].published_at = date(2027, 1, 1)
    assert _rules(verify(report, ctx)) == [("V3", "동향:T1")]


# ------------------------------------------------------------------ V4


def test_v4_all_common(report, ctx):
    report.signals[1].sent_ids = ["required-1", "required-2"]
    assert _rules(verify(report, ctx)) == [("V4", "신호:S2")]


# ------------------------------------------------------------------ V5


@pytest.mark.parametrize("verdict,lines", [("proven", []), ("partial", []), ("partial", [42]), ("missing", [42])])
def test_v5_bad_lines(report, ctx, verdict, lines):
    report.diagnoses[0] = Diagnosis(signal_id="S1", verdict=verdict, line_ids=lines)
    assert _rules(verify(report, ctx)) == [("V5", "진단:S1")]


def test_v5_no_materials(report, ctx):
    ctx.materials = None
    report.rewrites = []
    assert ("V5", "진단:S1") in _rules(verify(report, ctx))


def test_v5_unknown_signal(report, ctx):
    report.diagnoses.append(Diagnosis(signal_id="S9", verdict="missing"))
    assert _rules(verify(report, ctx)) == [("V5", "진단:S9")]


# ------------------------------------------------------------------ V6


def test_v6_invented_tokens(report, ctx):
    report.rewrites[0].after = "배치 장애를 Kubernetes로 30% 줄였습니다."
    vs = verify(report, ctx)
    assert _rules(vs) == [("V6", "고쳐쓰기:2")] and "Kubernetes" in vs[0].reason


def test_v6_unknown_line(report, ctx):
    report.rewrites.append(Rewrite(line_id=99, after="x"))
    assert _rules(verify(report, ctx)) == [("V6", "고쳐쓰기:99")]


# ------------------------------------------------------------------ V7


@pytest.mark.parametrize(
    "kw,needle",
    [
        (dict(signal_ids=["S9"]), "없는 신호"),
        (dict(fact_ids=["T9"]), "없는 사실"),
        (dict(minimum=["a", " "]), "최소 버전"),
        (dict(extension=[]), "확장 기준"),
    ],
)
def test_v7_proposals(report, ctx, kw, needle):
    report.proposals[0] = _proposal("P1", **kw)
    vs = verify(report, ctx)
    assert _rules(vs) == [("V7", "제안:P1")] and needle in vs[0].reason


def test_v7_more_than_two_proposals(report, ctx):
    """제안은 2개 고정: 초과분은 V7로 빠진다 (A17)."""
    while len(report.proposals) < 3:
        report.proposals.append(_proposal(f"P{len(report.proposals) + 1}"))
    vs = verify(report, ctx)
    assert ("V7", "제안:P3") in _rules(vs) and ("V7", "제안:P1") not in _rules(vs)


# ------------------------------------------------------------------ apply


def test_apply_cascades(report, ctx):
    report.signals[0].sent_ids = ["duties-99"]  # S1 → V1
    report.facts[0].url = "https://elsewhere.example/"  # T1 → V2
    vs = verify(report, ctx)
    out = apply(report, vs)
    assert [s.signal_id for s in out.signals] == ["S2"]
    assert out.facts == []
    assert [d.signal_id for d in out.diagnoses] == ["S2"]
    # P1은 S1에만 연결 → 빠짐, P2는 남음
    assert [p.proposal_id for p in out.proposals] == ["P2"]
    # 고쳐 쓰기는 남지만 빠진 신호 연결은 끊김
    assert out.rewrites[0].signal_ids == []
    # H1은 T1·S1 모두 빠짐 → 제외
    assert out.hypotheses == []
    assert out.coverage == Coverage(strong_total=0, strong_proven=0, strong_partial=0)
    items = {v.item_id for v in out.excluded}
    assert {"신호:S1", "동향:T1", "제안:P1", "가설:H1"} <= items
    # 원본은 그대로
    assert len(report.signals) == 2
    # 정리된 리포트는 다시 검사해도 깨끗하다
    assert verify(out, ctx) == []


def test_apply_strips_removed_fact_from_proposal(report, ctx):
    report.facts[0].quote = "없는 인용 문장입니다 정말로"
    out = apply(report, verify(report, ctx))
    assert out.proposals[0].fact_ids == []
    assert out.hypotheses[0].based_on == ["S1"]
    assert verify(out, ctx) == []


# ------------------------------------------------------------------ 엔진 리포트는 위반 0건

POSTINGS = sorted(FIX.glob("posting_*.txt")) + sorted((FIX / "golden_mini").glob("*.txt"))
MATERIALS = (
    "홍길동 | hong@example.com | 010-1234-5678\n"
    "사내 배치 서버 장애가 반복되어 Python 스크립트로 재시작을 자동화했습니다.\n"
    "Grafana 대시보드를 만들어 모델별 요청당 비용을 30% 줄였습니다.\n"
    "장애 대응 기록과 회고 문서를 위키에 정리했습니다.\n"
    "Kubernetes 클러스터에서 GPU 서빙을 운영했습니다.\n"
)


@pytest.mark.parametrize("path", POSTINGS, ids=lambda p: p.name)
@pytest.mark.parametrize("with_materials", [False, True])
def test_engine_reports_have_zero_violations(path, with_materials):
    mats = MATERIALS if with_materials else None
    r = analyze_text(path.read_text(encoding="utf-8"), materials_text=mats,
                     options=AnalyzeOptions(), today=TODAY)
    assert r.mode == "basic"
    assert r.excluded == []
    ctx = VerifyContext(posting=r.posting, judgements=r.judgements, materials=r.materials,
                        today=TODAY)
    assert verify(r, ctx) == []


def test_v4_info_only_signal_fails(report, ctx):
    """회귀: 정보(info) 문장만으로 된 신호도 V4 (예전엔 '전부 공통'만 잡았다)."""
    report.signals.append(Signal(signal_id="S3", name="점심과 연차", sent_ids=["intro-1"], score=4, level="medium"))
    out = [v for v in verify(report, ctx) if v.rule == "V4"]
    assert [(v.item_id, v.reason) for v in out] == [("신호:S3", "고유 근거 문장 없음 (정보·공통 문장만)")]
    report.signals[-1].sent_ids = ["intro-1", "required-1"]  # 정보 + 공통도 실패
    assert any(v.item_id == "신호:S3" for v in verify(report, ctx) if v.rule == "V4")
    report.signals[-1].sent_ids = ["intro-1", "preferred-1"]  # 고유 1개면 통과
    assert not [v for v in verify(report, ctx) if v.rule == "V4"]


def test_verify_without_external_skips_v2_keeps_v3(report, ctx):
    ctx.fetched_pages = {}
    assert any(v.rule == "V2" for v in verify(report, ctx))
    assert not [v for v in verify(report, ctx, check_external=False) if v.rule == "V2"]
    report.facts[0].published_at = date(2025, 1, 1)  # 12개월 초과 → V3는 여전히 잡는다
    assert [v.rule for v in verify(report, ctx, check_external=False) if v.item_id.startswith("동향:")] == ["V3"]


def test_shared_helpers_live_in_verify():
    from jdlens.ai import enrich
    from jdlens import verify as vmod

    assert enrich.months_before is vmod.months_before and enrich.invented_tokens is vmod.invented_tokens
    assert vmod.months_before(date(2026, 3, 31), 1) == date(2026, 2, 28)
