"""F9 검증 하네스: 화면에 내보내기 직전의 마지막 관문 (PRD §6 V1~V7).

`verify(report, ctx)`는 리포트 전체를 **독립적으로** 다시 검사한다. AI 단계(`ai/enrich.py`)가 이미
같은 규칙으로 걸렀더라도 여기서 한 번 더 본다. 기준은 리포트가 아니라 `VerifyContext`
(파이프라인이 직접 만든 공고·판정·내 자료·이번 실행에서 연 페이지)다.

`apply(report, violations)`는 걸린 항목을 빼고, 빠진 ID에 기대는 항목(진단·제안·가설·고쳐 쓰기의
연결)도 정리한 뒤 `report.excluded`에 붙인다. 엔진 결과만으로 된 리포트는 구조상 위반이 0건이다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from jdlens.engine.depth import depths, max_depth
from jdlens.models import (
    MIN_EXTENSION_CRITERIA,
    MIN_MINIMUM_CRITERIA,
    ChatAnswer,
    Coverage,
    Materials,
    Posting,
    Report,
    SentenceJudgement,
    Violation,
)

MIN_QUOTE_CHARS = 10
MAX_PROPOSALS = 2  # engine.propose.PROPOSAL_COUNT 와 같다 (DECISION A17)
STALE_MONTHS = 6
MAX_AGE_MONTHS = 12

# item_id 접두어 → apply가 어떤 목록에서 뺄지 안다
P_SIGNAL = "신호:"
P_DIAG = "진단:"
P_PROPOSAL = "제안:"
P_REWRITE = "고쳐쓰기:"
P_FACT = "동향:"
P_HYP = "가설:"
P_COMPANY = "회사정보:"
P_POST = "기술글:"
P_GATE = "걸림조건:"
P_REQ = "요건확인:"
P_HIRING = "채용안내:"
CHAT_ITEM = "대화"


@dataclass
class VerifyContext:
    posting: Posting
    judgements: list[SentenceJudgement]
    materials: Materials | None = None
    today: date = field(default_factory=date.today)
    fetched_pages: dict[str, str] = field(default_factory=dict, metadata={"doc": "url → 본문 텍스트"})


def months_before(today: date, months: int) -> date:
    """today에서 months개월 전 (말일은 그 달의 마지막 날로 맞춘다). enrich도 이 함수를 쓴다."""
    y, m = divmod(today.month - 1 - months, 12)
    year, month, day = today.year + y, m + 1, today.day
    while True:
        try:
            return date(year, month, day)
        except ValueError:
            day -= 1


def normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


# ---- V6 지어내기 검사 (enrich.ai_rewrite와 verify가 같은 함수를 쓴다) ----
BLANK_RE = re.compile(r"\[채워 넣기:[^\]]*\]")
LATIN_RE = re.compile(r"[A-Za-z][A-Za-z0-9+#./\-]*")
NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*")


def invented_tokens(after: str, original: str) -> list[str]:
    """빈칸 밖에서 원래 줄에 없는 영문 기술명(2자 이상)·숫자를 돌려준다 (V6)."""
    body = BLANK_RE.sub(" ", after)
    orig_low = original.lower()
    orig_numbers = set(NUMBER_RE.findall(LATIN_RE.sub(" ", original)))
    bad: list[str] = []
    for tok in LATIN_RE.findall(body):
        tok = tok.rstrip(".-/")
        if len(tok) >= 2 and tok.lower() not in orig_low:
            bad.append(tok)
    # 영문 토큰 안의 숫자(k8s, Python3)는 토큰 검사로 이미 다뤘으므로 숫자 검사에서 뺀다
    for num in NUMBER_RE.findall(LATIN_RE.sub(" ", body)):
        if num not in orig_numbers:
            bad.append(num)
    return list(dict.fromkeys(bad))


def new_numbers(summary: str, page: str) -> list[str]:
    """페이지에 없는 숫자 (회사 알아보기의 요약, A51). "8,700만"과 "8700만"은 같은 숫자로 본다."""
    known = {n.replace(",", "") for n in NUMBER_RE.findall(page)}
    return [n for n in dict.fromkeys(NUMBER_RE.findall(summary)) if n.replace(",", "") not in known]


# ---------------------------------------------------------------- 규칙


def verify_chat(answer: ChatAnswer, posting: Posting) -> list[Violation]:
    """V1 (대화): 답의 근거 문장 ID가 공고에 있어야 한다. 찾았다면 근거가 1개 이상."""
    known = posting.ids()
    unknown = [s for s in answer.sent_ids if s not in known]
    if unknown:
        return [Violation(rule="V1", item_id=CHAT_ITEM, reason=f"공고에 없는 문장 ID: {', '.join(unknown)}")]
    if answer.found and not answer.sent_ids:
        return [Violation(rule="V1", item_id=CHAT_ITEM, reason="근거 문장 ID 없는 답")]
    return []


def _v1_v4_signals(report: Report, ctx: VerifyContext) -> list[Violation]:
    out: list[Violation] = []
    known = ctx.posting.ids()
    cls = {j.sent_id: j.cls for j in ctx.judgements}
    for sg in report.signals:
        item = P_SIGNAL + sg.signal_id
        unknown = [s for s in sg.sent_ids if s not in known]
        if unknown:
            out.append(Violation(rule="V1", item_id=item, reason=f"공고에 없는 문장 ID: {', '.join(unknown)}"))
            continue
        # V4 (공통 위장): 신호는 고유(unique) 판정 문장을 1개 이상 가져야 한다.
        # 정보(info)·공통(common) 문장만으로 된 신호는 "이 공고만의 신호"가 아니다.
        if not any(cls.get(s) == "unique" for s in sg.sent_ids):
            out.append(Violation(rule="V4", item_id=item, reason="고유 근거 문장 없음 (정보·공통 문장만)"))
    return out


def _v2_v3_facts(report: Report, ctx: VerifyContext) -> list[Violation]:
    out: list[Violation] = []
    year_ago = months_before(ctx.today, MAX_AGE_MONTHS)
    half_ago = months_before(ctx.today, STALE_MONTHS)
    for f in report.facts:
        item = P_FACT + f.fact_id
        page = ctx.fetched_pages.get(f.url)
        if page is None:
            out.append(Violation(rule="V2", item_id=item, reason="이번 분석에서 읽은 페이지가 아님"))
            continue
        quote = normalize_ws(f.quote)
        if len(quote) < MIN_QUOTE_CHARS:
            out.append(Violation(rule="V2", item_id=item, reason=f"인용이 {MIN_QUOTE_CHARS}자 미만"))
            continue
        if quote not in normalize_ws(page):
            out.append(Violation(rule="V2", item_id=item, reason="인용이 페이지 본문에 없음"))
            continue
        d = f.published_at
        if d is None:  # 타입상 불가능하지만 독립 검사이므로 남긴다
            out.append(Violation(rule="V3", item_id=item, reason="날짜 없음"))
        elif d > ctx.today:
            out.append(Violation(rule="V3", item_id=item, reason=f"기준일보다 미래 날짜 ({d})"))
        elif d < year_ago:
            out.append(Violation(rule="V3", item_id=item, reason=f"12개월 초과 ({d})"))
        elif f.stale != (d < half_ago):
            want = "지난 소식" if d < half_ago else "최근 소식"
            out.append(Violation(rule="V3", item_id=item, reason=f"오래됨 표시가 틀림 ({d}는 {want})"))
    return out


def _company(report: Report, ctx: VerifyContext, *, check_pages: bool) -> list[Violation]:
    """회사 알아보기(A51): 인용이 읽은 페이지에 있고(V2), 글 날짜가 미래가 아니고(V3), 이어진 신호가 있다(V1)."""
    out: list[Violation] = []
    prof = report.company_profile
    if prof is None:
        return out
    sig_ids = {s.signal_id for s in report.signals}
    for item, x in [*((P_COMPANY + n.note_id, n) for n in prof.notes), *((P_POST + p.post_id, p) for p in prof.posts)]:
        quote, page = normalize_ws(x.quote), ctx.fetched_pages.get(x.url)
        if len(quote) < MIN_QUOTE_CHARS:
            out.append(Violation(rule="V2", item_id=item, reason=f"인용이 {MIN_QUOTE_CHARS}자 미만"))
        elif check_pages and page is None:
            out.append(Violation(rule="V2", item_id=item, reason="이번 분석에서 읽은 페이지가 아님"))
        elif check_pages and quote not in normalize_ws(page or ""):
            out.append(Violation(rule="V2", item_id=item, reason="인용이 페이지 본문에 없음"))
    for p in prof.posts:
        unknown = [s for s in p.signal_ids if s not in sig_ids]
        if p.published_at is not None and p.published_at > ctx.today:
            out.append(Violation(rule="V3", item_id=P_POST + p.post_id, reason=f"기준일보다 미래 날짜 ({p.published_at})"))
        elif unknown:
            out.append(Violation(rule="V1", item_id=P_POST + p.post_id, reason=f"없는 신호 ID: {', '.join(unknown)}"))
    return out


def _v5_diagnoses(report: Report, ctx: VerifyContext) -> list[Violation]:
    out: list[Violation] = []
    sig_ids = {s.signal_id for s in report.signals}
    line_ids = {ln.line_id for ln in ctx.materials.lines} if ctx.materials else set()
    line_depths = depths(ctx.materials)
    for d in report.diagnoses:
        item = P_DIAG + d.signal_id
        if d.signal_id not in sig_ids:
            out.append(Violation(rule="V5", item_id=item, reason="없는 신호에 대한 진단"))
            continue
        bad = [i for i in d.line_ids if i not in line_ids]
        if d.verdict in ("proven", "partial"):
            if not d.line_ids:
                out.append(Violation(rule="V5", item_id=item, reason="증명됨·일부인데 근거 줄 없음"))
            elif bad:
                out.append(Violation(rule="V5", item_id=item, reason=f"없는 줄 번호: {', '.join(map(str, bad))}"))
        elif bad:
            out.append(Violation(rule="V5", item_id=item, reason=f"없는 줄 번호: {', '.join(map(str, bad))}"))
        # V5-b: 적힌 깊이는 근거 줄을 코드로 다시 본 값과 같아야 한다. 비어 있는 것은 "아직 안 붙임"이라 넘긴다.
        if d.depth is not None and not bad and d.depth != max_depth(d.line_ids, line_depths):
            if not any(v.item_id == item for v in out):
                out.append(Violation(rule="V5", item_id=item, reason="근거 줄과 맞지 않는 증거 깊이"))
    return out


def _v6_rewrites(report: Report, ctx: VerifyContext) -> list[Violation]:
    out: list[Violation] = []
    for r in report.rewrites:
        item = P_REWRITE + str(r.line_id)
        original = ctx.materials.text_of(r.line_id) if ctx.materials else None
        if original is None:
            out.append(Violation(rule="V6", item_id=item, reason="없는 줄 번호"))
            continue
        bad = invented_tokens(r.after, original)
        if bad:
            out.append(Violation(rule="V6", item_id=item, reason=f"원래 줄에 없는 기술명·숫자: {', '.join(bad)}"))
    return out


def _v7_proposals(report: Report, ctx: VerifyContext) -> list[Violation]:
    out: list[Violation] = []
    sig_ids = {s.signal_id for s in report.signals}
    fact_ids = {f.fact_id for f in report.facts}
    for k, p in enumerate(report.proposals):
        item = P_PROPOSAL + p.proposal_id
        reason: str | None = None
        unknown_s = [s for s in p.signal_ids if s not in sig_ids]
        unknown_f = [f for f in p.fact_ids if f not in fact_ids]
        if not p.signal_ids:
            reason = "연결된 신호 없음"
        elif unknown_s:
            reason = f"없는 신호 ID: {', '.join(unknown_s)}"
        elif unknown_f:
            reason = f"없는 사실 ID: {', '.join(unknown_f)}"
        elif len([c for c in p.minimum if c.strip()]) < MIN_MINIMUM_CRITERIA:
            reason = f"최소 버전 완료 기준이 {MIN_MINIMUM_CRITERIA}개 미만"
        elif len([c for c in p.extension if c.strip()]) < MIN_EXTENSION_CRITERIA:
            reason = "확장 기준 없음"
        elif k >= MAX_PROPOSALS:
            reason = f"제안은 {MAX_PROPOSALS}개까지 (초과분)"
        if reason:
            out.append(Violation(rule="V7", item_id=item, reason=reason))
    return out


def _v1_hypotheses(report: Report, ctx: VerifyContext) -> list[Violation]:
    out: list[Violation] = []
    ids = {s.signal_id for s in report.signals} | {f.fact_id for f in report.facts}
    for h in report.hypotheses:
        unknown = [b for b in h.based_on if b not in ids]
        if not h.based_on:
            out.append(Violation(rule="V1", item_id=P_HYP + h.hypothesis_id, reason="근거 ID 없음"))
        elif unknown:
            out.append(Violation(rule="V1", item_id=P_HYP + h.hypothesis_id,
                                 reason=f"없는 근거 ID: {', '.join(unknown)}"))
    return out


def _v1_v5_gates_requirements(report: Report, ctx: VerifyContext) -> list[Violation]:
    """걸림 조건의 문장 ID(V1), 공통 요건 확인의 문장 ID(V1)·줄 번호(V5)가 실제로 있는가."""
    out: list[Violation] = []
    known = ctx.posting.ids()
    for k, g in enumerate(report.gates):
        unknown = [s for s in g.sent_ids if s not in known]
        if unknown:
            out.append(Violation(rule="V1", item_id=f"{P_GATE}{k}", reason=f"공고에 없는 문장 ID: {', '.join(unknown)}"))
    for k, h in enumerate(report.hiring):
        unknown = [s for s in h.sent_ids if s not in known]
        if unknown:
            out.append(Violation(rule="V1", item_id=f"{P_HIRING}{k}", reason=f"공고에 없는 문장 ID: {', '.join(unknown)}"))
        elif not h.sent_ids and not (h.from_title and ctx.posting.title):
            out.append(Violation(rule="V1", item_id=f"{P_HIRING}{k}", reason="근거 문장도 제목 근거도 없음"))
    line_ids = {ln.line_id for ln in ctx.materials.lines} if ctx.materials else set()
    for c in report.requirement_checks:
        item = P_REQ + c.sent_id
        if c.sent_id not in known:
            out.append(Violation(rule="V1", item_id=item, reason=f"공고에 없는 문장 ID: {c.sent_id}"))
            continue
        bad = [i for i in c.line_ids if i not in line_ids]
        if bad:
            out.append(Violation(rule="V5", item_id=item, reason=f"없는 줄 번호: {', '.join(map(str, bad))}"))
        elif c.status == "found" and not c.line_ids:
            out.append(Violation(rule="V5", item_id=item, reason="자료에 보인다고 했는데 근거 줄 없음"))
    return out


def _v3_facts_only(report: Report, ctx: VerifyContext) -> list[Violation]:
    """V2(페이지 대조)를 할 수 없을 때(연 페이지 본문이 없을 때)의 날짜 검사만."""
    pages = {f.url: normalize_ws(f.quote) for f in report.facts}
    ctx2 = VerifyContext(posting=ctx.posting, judgements=ctx.judgements, materials=ctx.materials,
                         today=ctx.today, fetched_pages=pages)
    return [v for v in _v2_v3_facts(report, ctx2) if v.rule == "V3"]


def verify(report: Report, ctx: VerifyContext, *, check_external: bool = True) -> list[Violation]:
    """리포트 전체를 V1~V7로 검사한다. 리포트를 바꾸지 않는다.

    check_external=False: 이번 실행에서 연 페이지 본문이 없어 V2를 다시 증명할 수 없는 경우
    (예: 클라이언트가 보낸 리포트를 다시 검사할 때). V2는 건너뛰고 V3 날짜 검사만 한다.
    """
    facts = _v2_v3_facts(report, ctx) if check_external else _v3_facts_only(report, ctx)
    return [
        *_v1_v4_signals(report, ctx),
        *_v5_diagnoses(report, ctx),
        *_v7_proposals(report, ctx),
        *_v6_rewrites(report, ctx),
        *facts,
        *_company(report, ctx, check_pages=check_external),
        *_v1_hypotheses(report, ctx),
        *_v1_v5_gates_requirements(report, ctx),
    ]


# ---------------------------------------------------------------- 적용


def _ids(violations: list[Violation], prefix: str) -> set[str]:
    return {v.item_id[len(prefix):] for v in violations if v.item_id.startswith(prefix)}


def _coverage(report: Report) -> Coverage:
    strong = {s.signal_id for s in report.signals if s.level == "strong"}
    verdict = {d.signal_id: d.verdict for d in report.diagnoses}
    return Coverage(
        strong_total=len(strong),
        strong_proven=sum(1 for s in strong if verdict.get(s) == "proven"),
        strong_partial=sum(1 for s in strong if verdict.get(s) == "partial"),
    )


def apply(report: Report, violations: list[Violation]) -> Report:
    """위반 항목과, 빠진 ID에만 기대던 항목을 뺀 새 리포트. 뺀 것은 excluded에 붙는다."""
    if not violations:
        return report
    r = report.model_copy(deep=True)
    excluded = list(violations)

    bad_sig = _ids(violations, P_SIGNAL)
    bad_fact = _ids(violations, P_FACT)
    r.signals = [s for s in r.signals if s.signal_id not in bad_sig]
    r.facts = [f for f in r.facts if f.fact_id not in bad_fact]
    live_sig = {s.signal_id for s in r.signals}
    live_fact = {f.fact_id for f in r.facts}

    # 진단: 위반이거나, 신호가 빠진 것
    bad_diag = _ids(violations, P_DIAG)
    diags = []
    for d in r.diagnoses:
        if d.signal_id in bad_diag:
            continue
        if d.signal_id not in live_sig:
            continue  # 신호 위반에 이미 기록됨
        diags.append(d)
    r.diagnoses = diags

    # 제안: 위반이면 빼고, 빠진 신호·사실 연결은 끊는다. 신호가 하나도 안 남으면 뺀다
    bad_prop = _ids(violations, P_PROPOSAL)
    props = []
    for p in r.proposals:
        if p.proposal_id in bad_prop:
            continue
        sids = [s for s in p.signal_ids if s in live_sig]
        if not sids:
            excluded.append(Violation(rule="V7", item_id=P_PROPOSAL + p.proposal_id,
                                      reason="연결된 신호가 모두 검증에서 빠짐"))
            continue
        p.signal_ids = sids
        p.fact_ids = [f for f in p.fact_ids if f in live_fact]
        props.append(p)
    r.proposals = props

    bad_rw = _ids(violations, P_REWRITE)
    rws = []
    for rw in r.rewrites:
        if str(rw.line_id) in bad_rw:
            continue
        rw.signal_ids = [s for s in rw.signal_ids if s in live_sig]
        rws.append(rw)
    r.rewrites = rws

    bad_hyp = _ids(violations, P_HYP)
    hyps = []
    for h in r.hypotheses:
        if h.hypothesis_id in bad_hyp:
            continue
        based = [b for b in h.based_on if b in live_sig or b in live_fact]
        if not based:
            excluded.append(Violation(rule="V1", item_id=P_HYP + h.hypothesis_id,
                                      reason="근거가 모두 검증에서 빠짐"))
            continue
        h.based_on = based
        hyps.append(h)
    r.hypotheses = hyps

    if r.company_profile is not None:
        bad_note, bad_post = _ids(violations, P_COMPANY), _ids(violations, P_POST)
        prof = r.company_profile
        prof.notes = [n for n in prof.notes if n.note_id not in bad_note]
        prof.posts = [p for p in prof.posts if p.post_id not in bad_post]
        for p in prof.posts:
            p.signal_ids = [s for s in p.signal_ids if s in live_sig]
            if not p.signal_ids:
                p.guess = ""  # 신호와 이은 추론이라 신호가 빠지면 함께 뺀다

    bad_gate = _ids(violations, P_GATE)
    if bad_gate:
        r.gates = [g for k, g in enumerate(r.gates) if str(k) not in bad_gate]
    bad_hiring = _ids(violations, P_HIRING)
    if bad_hiring:
        r.hiring = [h for k, h in enumerate(r.hiring) if str(k) not in bad_hiring]
    bad_req = _ids(violations, P_REQ)
    if bad_req:
        r.requirement_checks = [c for c in r.requirement_checks if c.sent_id not in bad_req]

    if r.coverage is not None:
        r.coverage = _coverage(r)
    r.excluded = [*r.excluded, *excluded]
    return r


__all__ = ["VerifyContext", "verify", "verify_chat", "apply", "months_before", "normalize_ws", "invented_tokens"]
