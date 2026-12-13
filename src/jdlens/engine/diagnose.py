"""내 자료 진단 (PRD F4): 신호마다 내 자료 줄에서 근거를 찾아 증명됨/일부/없음으로 판정한다.

결정적 규칙 (LLM 없음)
1. 신호의 용어 프로필
   - 뚜렷한 용어(distinctive, 가중치 3): 신호 문장의 기준선 밖 기술명(tech), 환경·제약(context),
     도메인(domain), 만드는 산출물 낱말(making 의 앞부분. 예: 스크립트·대시보드·문서)
   - 일반 용어(가중치 1): 신호 문장의 content_tokens (한글은 ko_stem 줄기)
   - 기준선 용어(가중치 0.5): 신호 문장이 걸린 기준선 공통 항목의 키워드
2. 줄 점수 = 용어 적중 가중합 + 글자쌍(bigram) 겹침(약한 보조, 최대 0.8)
3. 판정
   - proven : 어떤 줄이 뚜렷한 용어에 적중하고 같은 줄에 행동·성과 단서(만들/개발/구축/운영/개선/
              자동화/줄/높/%, built/automated/reduced …, 숫자)가 있음.
              뚜렷한 용어가 없는 신호는 일반 용어 3개 이상 적중 + 단서로 증명.
   - partial: 위는 아니지만 줄 점수 ≥ PARTIAL_MIN
   - missing: 나머지
4. line_ids = 점수 상위 ≤3 줄 (proven/partial 에서만). note 는 일치한 '공고 쪽 용어'만 적고 줄을 인용하지 않는다.
"""
from __future__ import annotations

import re

from jdlens.engine.baseline import Baseline, has_hangul, normalize
from jdlens.engine.classify import (
    collect_specifics,
    content_tokens,
    strip_bullet,
    tag_kind,
    tag_value,
)
from jdlens.engine.signals import topic_units
from jdlens.models import Coverage, Diagnosis, Materials, Posting, Signal

W_DISTINCT = 3.0
W_TOKEN = 1.0
W_BASELINE = 0.5
W_BIGRAM_MAX = 0.8
PARTIAL_MIN = 2.0
PROVEN_TOKEN_MIN = 3  # 뚜렷한 용어가 없는 신호의 증명 기준 (일반 용어 적중 수)
MAX_LINES = 3

_CUE = re.compile(
    r"만들|만든|만듦|개발|구축|운영|개선|자동화|줄였|줄이|줄여|단축|절감|높였|높이|높여|향상|도입|설계|"
    r"작성|구현|배포|표준화|정리|%|퍼센트|\d|"
    r"\b(?:built?|building|automat\w*|reduc\w*|improv\w*|implement\w*|design\w*|develop\w*|"
    r"deploy\w*|creat\w*|wrote|written|launch\w*|led|cut|increas\w*|operat\w*|migrat\w*)\b",
    re.IGNORECASE,
)


def _present(term: str, text: str) -> bool:
    """term(소문자)이 text(소문자)에 있는가. 영문은 앞 경계를 본다."""
    if not term:
        return False
    if has_hangul(term):
        return term in text
    return re.search(r"(?<![a-z0-9])" + re.escape(term), text) is not None


def _bigrams(text: str) -> set[str]:
    return topic_units(text)


class _Profile:
    def __init__(self) -> None:
        self.distinct: list[str] = []
        self.tokens: list[str] = []
        self.base: list[str] = []
        self.units: set[str] = set()

    def add(self, bucket: list[str], term: str) -> None:
        t = term.lower().strip()
        if len(t) >= 2 and t not in bucket:
            bucket.append(t)


def _profile(signal: Signal, posting: Posting, baseline: Baseline) -> _Profile:
    p = _Profile()
    smap = {s.sent_id: s for s in posting.sentences}
    for sid in signal.sent_ids:
        s = smap.get(sid)
        if s is None:
            continue
        for tag in collect_specifics(s, baseline):
            kind, val = tag_kind(tag), tag_value(tag)
            if kind in ("tech", "context", "domain"):
                p.add(p.distinct, val)
            elif kind == "making":
                p.add(p.distinct, val.split("+", 1)[0])
        for tok in content_tokens(s.text):
            p.add(p.tokens, tok)
        for kws in baseline.common_hits(s.text).values():
            for kw in kws:
                if len(kw) <= 20 and not re.search(r"[\\\[\]()?*+|^$]", kw):
                    p.add(p.base, normalize(kw))
        p.units |= topic_units(s.text)
    p.tokens = [t for t in p.tokens if t not in p.distinct]
    p.base = [t for t in p.base if t not in p.distinct and t not in p.tokens]
    return p


class _LineScore:
    __slots__ = ("line_id", "score", "distinct", "tokens", "base", "cue")

    def __init__(self, line_id: int) -> None:
        self.line_id = line_id
        self.score = 0.0
        self.distinct: list[str] = []
        self.tokens: list[str] = []
        self.base: list[str] = []
        self.cue = False


def _score_line(line_id: int, text: str, p: _Profile) -> _LineScore:
    ls = _LineScore(line_id)
    low = normalize(strip_bullet(text))
    ls.distinct = [t for t in p.distinct if _present(t, low)]
    ls.tokens = [t for t in p.tokens if _present(t, low)]
    ls.base = [t for t in p.base if _present(t, low)]
    ls.cue = bool(_CUE.search(low))
    score = W_DISTINCT * len(ls.distinct) + W_TOKEN * len(ls.tokens) + W_BASELINE * len(ls.base)
    lu = _bigrams(text)
    if p.units and lu:
        inter = len(p.units & lu)
        coeff = inter / min(len(p.units), len(lu))
        if inter >= 2 and coeff >= 0.25:
            score += W_BIGRAM_MAX * min(1.0, coeff)
    ls.score = score
    return ls


def _is_proven(ls: _LineScore, p: _Profile) -> bool:
    if not ls.cue:
        return False
    if p.distinct:
        return bool(ls.distinct)
    return len(ls.tokens) >= PROVEN_TOKEN_MIN


def _terms_text(scored: list[_LineScore]) -> str:
    seen: list[str] = []
    for ls in scored:
        for t in ls.distinct + ls.tokens + ls.base:
            if t not in seen:
                seen.append(t)
    return ", ".join(seen[:4])


def diagnose_signal(signal: Signal, posting: Posting, materials: Materials, baseline: Baseline) -> Diagnosis:
    p = _profile(signal, posting, baseline)
    scored = [_score_line(ln.line_id, ln.text, p) for ln in materials.lines]
    scored = [s for s in scored if s.score > 0]
    scored.sort(key=lambda s: (-s.score, s.line_id))

    proven = [s for s in scored if _is_proven(s, p)]
    if proven:
        top = proven[:MAX_LINES]
        # 증명 줄을 앞에, 부족하면 점수 높은 다른 줄로 채움
        rest = [s for s in scored if s not in top and s.score >= PARTIAL_MIN]
        lines = (top + rest)[:MAX_LINES]
        terms = _terms_text(top)
        return Diagnosis(
            signal_id=signal.signal_id,
            verdict="proven",
            line_ids=[s.line_id for s in lines],
            note=f"신호의 핵심 용어({terms})가 내 자료에 직접 나오고, 만들거나 개선한 행동·성과 표현이 함께 있어요.",
        )

    partial = [s for s in scored if s.score >= PARTIAL_MIN]
    if partial:
        top = partial[:MAX_LINES]
        terms = _terms_text(top)
        if any(s.distinct for s in top):
            why = "용어는 겹치지만 만들거나 개선한 행동·성과 표현이 없어요."
        elif p.distinct:
            miss = ", ".join(p.distinct[:3])
            why = f"관련 주제는 있지만 이 신호의 핵심 용어({miss})는 나오지 않아요."
        else:
            why = "관련 주제는 있지만 직접 해 본 결과로는 읽히지 않아요."
        return Diagnosis(
            signal_id=signal.signal_id,
            verdict="partial",
            line_ids=[s.line_id for s in top],
            note=f"일부만 맞아요. 겹치는 용어: {terms}. {why}",
        )

    key = ", ".join((p.distinct + p.tokens)[:3])
    note = "내 자료에서 이 신호와 겹치는 줄을 찾지 못했어요."
    if key:
        note += f" 공고 쪽 핵심 용어: {key}."
    return Diagnosis(signal_id=signal.signal_id, verdict="missing", line_ids=[], note=note)


def diagnose(
    signals: list[Signal], posting: Posting, materials: Materials, baseline: Baseline
) -> list[Diagnosis]:
    """신호마다 진단 1개 (신호 순서). 자료가 비어 있어도 missing 으로 돌려준다."""
    return [diagnose_signal(s, posting, materials, baseline) for s in signals]


def coverage(signals: list[Signal], diagnoses: list[Diagnosis]) -> Coverage:
    dmap = {d.signal_id: d for d in diagnoses}
    strong = [s for s in signals if s.level == "strong"]
    proven = sum(1 for s in strong if dmap.get(s.signal_id) and dmap[s.signal_id].verdict == "proven")
    partial = sum(1 for s in strong if dmap.get(s.signal_id) and dmap[s.signal_id].verdict == "partial")
    return Coverage(strong_total=len(strong), strong_proven=proven, strong_partial=partial)
