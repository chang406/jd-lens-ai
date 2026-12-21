"""내 자료 진단 (PRD F4): 신호마다 내 자료 줄에서 근거를 찾아 증명됨/일부/없음으로 판정한다.

결정적 규칙 (LLM 없음)
1. 신호의 프로필
   - 뚜렷한 근거(distinct, 가중치 3, 어디에 나와도 됨): 기준선 밖 기술명(tech), 환경·제약(context), 도메인(domain)
   - 핵심 개념(head concepts): 신호 **이름**에 나온 개념 + 신호가 **만드는 산출물**(making 의 앞부분)의 개념.
     개념은 기준선 YAML `concepts` 의 동의어 묶음이다 (모니터링 ~ 알림·nvidia-smi·대시보드 …).
   - 주제 개념(topic concepts, 가중치 2): 신호 문장 전체에 나온 개념 (점수에만 씀)
   - 일반 용어(가중치 1): 신호 문장의 content_tokens 에서 일반어(경험·개발·업무·데이터·단순히 …)를 뺀 것
   - 기준선 용어(가중치 0.5): 신호 문장이 걸린 기준선 공통 항목의 키워드 (설명에는 쓰지 않음)
2. 줄 점수 = 위 적중의 가중합 + 글자쌍(bigram) 겹침(약한 보조, 최대 0.8)
3. 판정
   - proven : 줄에 행동 동사(만들·개발·구축·작성 …, built·automated …)가 있고,
              (a) 뚜렷한 근거가 줄에 있거나
              (b) 핵심 개념이 그 행동의 **대상**(목적어 머리 낱말, 또는 '봇·도구·대시보드' 같은 일반 결과물
                  바로 앞 수식어)으로 나옴. 산출물 개념(문서화·도구·리포트)은 행동 낱말 자체("문서화했습니다")도 인정.
              예: "문서 요약 챗봇을 만들었다"의 '문서'는 대상이 아니라 수식어라 '운영 문서 작성' 신호를 증명하지 못한다.
              핵심 개념도 뚜렷한 근거도 없는 신호는 일반 용어 3개 이상 + 행동 동사.
   - partial: 위는 아니지만 줄 점수 ≥ PARTIAL_MIN
   - missing: 나머지
4. line_ids = 점수 상위 ≤3 줄 (proven/partial 에서만). note 는 '공고 쪽 개념·용어'만 적고 줄을 인용하지 않는다.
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
from jdlens.engine.materials import is_label_line
from jdlens.engine.signals import topic_units
from jdlens.models import Coverage, Diagnosis, Materials, Posting, Signal

W_DISTINCT = 3.0
W_CONCEPT = 2.0      # 핵심 개념 (이름·산출물)
W_TOPIC = 1.5        # 주제 개념 (신호 문장 어딘가) — 혼자서는 '일부'가 되지 않는다
W_TOKEN = 1.0
W_BASELINE = 0.5
W_BIGRAM_MAX = 0.8
PARTIAL_MIN = 2.0
PROVEN_TOKEN_MIN = 3  # 핵심 개념도 뚜렷한 근거도 없는 신호의 증명 기준 (일반 용어 적중 수)
MAX_LINES = 3
NOTE_TERMS = 3

# 행동·성과 동사 (줄에서 '무엇을 했는가'의 자리를 찾는다)
_ACTION_KO = re.compile(
    r"만들|만든|만듦|개발|구축|구현|작성|자동화|운영|개선|도입|설계|배포|정리|제작|표준화|최적화|"
    r"줄였|줄이|줄여|단축|절감|높였|높여|향상|마이그레이션|적용|연동|구성|수집|시각화|문서화|기여"
)
_ACTION_EN = re.compile(
    r"^(?:built?|building|automat\w*|reduc\w*|improv\w*|implement\w*|design\w*|develop\w*|deploy\w*|"
    r"creat\w*|wrote|written|writ\w*|launch\w*|led|cut|increas\w*|operat\w*|migrat\w*|configur\w*|"
    r"integrat\w*|maintain\w*|document\w*|set)$"
)
_CUE = re.compile(_ACTION_KO.pattern + r"|%|퍼센트|\d", re.IGNORECASE)
# 목적어 뒤에 붙는 조사 / 수단·장소·연결을 뜻하는 낱말 끝 (이런 낱말은 행동의 대상이 아니다)
_OBJ_PARTICLE = re.compile(r"(?:을|를)$")
_NOT_OBJECT = re.compile(r"(?:으로|로|에서|에게|에|와|과|하고|하며|고|며|면|서|게|히|도록|[,.])$")
# 머리 낱말이 이것이면 바로 앞 수식어가 결과물의 성격을 말한다 ("알림 봇", "모니터링 대시보드")
_GENERIC_HEADS = (
    "봇", "bot", "시스템", "system", "도구", "툴", "tool", "서비스", "service", "서버", "server",
    "파이프라인", "pipeline", "플랫폼", "platform", "대시보드", "dashboard", "스크립트", "script",
    "기능", "모듈", "module", "환경", "체계", "자동화", "프로그램", "앱", "app",
)
_EN_SKIP = {"a", "an", "the", "our", "my", "internal", "new", "in-house"}

# 진단 프로필에서 빼는 일반어 (줄기 기준). 어디에나 나와 '맞았다'는 근거가 못 된다.
_GENERIC = {
    "단순히", "단순", "단순한", "경험", "개발", "업무", "데이터", "시스템", "운영", "관리", "작업", "프로세스",
    "기능", "문제", "현장", "과정", "방식", "수준", "내부", "사내", "참여", "지원", "기여", "목표", "완성",
    "처음", "끝까지", "하나", "인턴", "선임", "엔지니어", "방법", "결과", "상태", "확인", "최신", "다양",
    "역할", "구조", "이해", "기반", "작성", "개선", "구축", "설계", "자동화", "표준화", "최신화", "도입",
    "고객", "제품", "모델", "학습", "기술", "필요", "가능", "수행", "진행", "담당", "능력", "역량",
    "동안", "대응", "이슈", "환경", "방향", "형태", "중심", "부분", "정도", "실제", "직접", "반복",
    "the", "and", "for", "with", "of", "to", "in", "on", "our", "you", "we", "experience",
}
_ADVERB = re.compile(r"(?:히|게|적으로|으로서|로서)$")


def _present(term: str, text: str) -> bool:
    """term(소문자)이 text(소문자)에 있는가. 영문은 앞 경계를 본다."""
    if not term:
        return False
    if has_hangul(term):
        return term in text
    return re.search(r"(?<![a-z0-9])" + re.escape(term), text) is not None


def _meaningful(tok: str) -> bool:
    if tok in _GENERIC or tok.isdigit():
        return False
    if has_hangul(tok):
        return len(tok) >= 2 and not _ADVERB.search(tok)
    return len(tok) >= 3


class _Profile:
    def __init__(self) -> None:
        self.distinct: list[str] = []      # tech·context·domain 값 (어디서든)
        self.making: list[str] = []        # 만드는 산출물 낱말
        self.head_concepts: list[str] = [] # 이름 개념 + 산출물 개념
        self.topic_concepts: list[str] = []
        self.tokens: list[str] = []
        self.base: list[str] = []
        self.units: set[str] = set()
        self.covered: set[str] = set()  # 핵심 개념에 이미 들어 있는 낱말 (설명에서 겹쳐 보이지 않게)

    @staticmethod
    def add(bucket: list[str], term: str) -> None:
        t = term.lower().strip()
        if len(t) >= 2 and t not in bucket:
            bucket.append(t)

    def key_terms(self) -> list[str]:
        """설명에 보일 공고 쪽 핵심 (개념 이름 > 환경·도메인 > 긴 기술명 > 산출물 > 짧은 약어 > 일반 용어)."""
        out: list[str] = []
        long_tech = [t for t in self.distinct if has_hangul(t) or len(t) >= 4]
        short = [t for t in self.distinct if t not in long_tech]
        core = self.head_concepts + [t for t in long_tech + self.making if t not in self.covered]
        for t in core or (self.topic_concepts + short + self.tokens):
            if t not in out and not any(t != o and t in o for o in out):
                out.append(t)
        return out


def _profile(signal: Signal, posting: Posting, baseline: Baseline) -> _Profile:
    p = _Profile()
    smap = {s.sent_id: s for s in posting.sentences}
    for c in baseline.concepts_in(signal.name):
        if c not in p.head_concepts:
            p.head_concepts.append(c)
    for sid in signal.sent_ids:
        s = smap.get(sid)
        if s is None:
            continue
        for tag in collect_specifics(s, baseline):
            kind, val = tag_kind(tag), tag_value(tag)
            if kind in ("tech", "context", "domain"):
                p.add(p.distinct, val)
            elif kind == "making":
                obj = val.split("+", 1)[0]
                p.add(p.making, obj)
                for c in baseline.concepts_in(obj):
                    if c not in p.head_concepts:
                        p.head_concepts.append(c)
        for c in baseline.concepts_in(s.text):
            if c not in p.topic_concepts:
                p.topic_concepts.append(c)
        for tok in content_tokens(s.text):
            if _meaningful(tok):
                p.add(p.tokens, tok)
        for kws in baseline.common_hits(s.text).values():
            for kw in kws:
                if len(kw) <= 20 and not re.search(r"[\\\[\]()?*+|^$]", kw):
                    p.add(p.base, normalize(kw))
        p.units |= topic_units(s.text)
    p.topic_concepts = [c for c in p.topic_concepts if c not in p.head_concepts]
    p.covered = {t for t in p.distinct + p.making if set(baseline.concepts_in(t)) & set(p.head_concepts)}
    p.tokens = [t for t in p.tokens if t not in p.distinct and t not in p.making]
    p.base = [t for t in p.base if t not in p.distinct and t not in p.tokens and t not in p.making]
    return p


def object_slots(text: str) -> tuple[list[str], list[str]]:
    """줄에서 행동의 대상 자리 낱말과 행동 낱말을 찾는다. (대상 낱말들, 행동 낱말들) — 모두 소문자.

    - 한국어: 행동 동사 낱말 앞 3낱말 안에서 가장 가까운 '을/를' 낱말이 목적어 머리. 없으면 바로 앞 낱말
      (조사가 없을 때만: "대시보드 구축"). 머리가 '봇·도구·대시보드' 같은 일반 결과물이면 바로 앞 낱말도 대상.
    - 영어: 행동 동사 뒤 4낱말 (관사·수식어 일부 제외).
    """
    words = normalize(strip_bullet(text)).split()
    objs: list[str] = []
    acts: list[str] = []
    for i, w in enumerate(words):
        if has_hangul(w):
            if not _ACTION_KO.search(w) or i == 0:
                continue
            acts.append(w)
            head_idx = None
            for k in range(i - 1, max(-1, i - 4), -1):
                if _OBJ_PARTICLE.search(words[k]) and has_hangul(words[k]):
                    head_idx = k
                    break
                if _NOT_OBJECT.search(words[k]) and has_hangul(words[k]):
                    break
            if head_idx is None:
                prev = words[i - 1]
                if not _NOT_OBJECT.search(prev) and not _OBJ_PARTICLE.search(prev):
                    head_idx = i - 1
            if head_idx is None:
                continue
            head = _OBJ_PARTICLE.sub("", words[head_idx]) if has_hangul(words[head_idx]) else words[head_idx]
            objs.append(head)
            if head_idx >= 1 and head.endswith(_GENERIC_HEADS):
                mod = words[head_idx - 1]
                if not _NOT_OBJECT.search(mod):
                    objs.append(mod)
        else:
            core = re.sub(r"[^a-z0-9+#/\-]", "", w)
            if not _ACTION_EN.match(core):
                continue
            acts.append(core)
            taken = 0
            for nxt in words[i + 1 :]:
                if taken >= 4 or nxt.endswith((",", ".")) and taken:
                    break
                n = re.sub(r"[^a-z0-9+#/\-가-힣]", "", nxt)
                if n in _EN_SKIP or not n:
                    continue
                objs.append(n)
                taken += 1
    return objs, acts


def action_words(text: str) -> list[str]:
    """줄에 나온 행동 낱말(글자 그대로). 증거 깊이(F14)가 '만든 것이 있는가'를 볼 때 쓴다."""
    out: list[str] = []
    for w in text[:600].split():
        if has_hangul(w):
            m = _ACTION_KO.search(w)
            hit = m.group(0) if m else ""
        else:
            core = re.sub(r"[^a-z0-9+#/\-]", "", w.lower())
            hit = re.sub(r"[^A-Za-z]", "", w) if _ACTION_EN.match(core) else ""
        if hit and hit not in out:
            out.append(hit)
    return out


class _LineScore:
    __slots__ = ("line_id", "score", "distinct", "making", "concepts", "obj_concepts", "tokens", "base", "cue")

    def __init__(self, line_id: int) -> None:
        self.line_id = line_id
        self.score = 0.0
        self.distinct: list[str] = []
        self.making: list[str] = []
        self.concepts: list[str] = []
        self.obj_concepts: list[str] = []
        self.tokens: list[str] = []
        self.base: list[str] = []
        self.cue = False


def _concept_hit(baseline: Baseline, name: str, text: str) -> bool:
    m = baseline.concept_matcher(name)
    return bool(m and m.any(text))


def _score_line(line_id: int, text: str, p: _Profile, baseline: Baseline) -> _LineScore:
    ls = _LineScore(line_id)
    low = normalize(strip_bullet(text))
    ls.distinct = [t for t in p.distinct if _present(t, low)]
    ls.making = [t for t in p.making if _present(t, low)]
    ls.concepts = [c for c in p.head_concepts + p.topic_concepts if _concept_hit(baseline, c, low)]
    ls.tokens = [t for t in p.tokens if _present(t, low)]
    ls.base = [t for t in p.base if _present(t, low)]
    ls.cue = bool(_CUE.search(low))
    objs, acts = object_slots(text)
    if acts:
        for c in p.head_concepts:
            in_obj = any(_concept_hit(baseline, c, o) for o in objs)
            in_act = baseline.is_deliverable_concept(c) and any(_concept_hit(baseline, c, a) for a in acts)
            if in_obj or in_act:
                ls.obj_concepts.append(c)
        for t in p.making:
            if any(_present(t, o) for o in objs) and t not in ls.obj_concepts:
                ls.obj_concepts.append(t)
    score = (
        W_DISTINCT * len(ls.distinct)
        + W_DISTINCT * len([t for t in ls.making if t not in ls.distinct])
        + W_CONCEPT * len([c for c in ls.concepts if c in p.head_concepts])
        + W_TOPIC * len([c for c in ls.concepts if c not in p.head_concepts])
        + W_TOKEN * len(ls.tokens)
        + W_BASELINE * len(ls.base)
    )
    lu = topic_units(text)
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
    if ls.distinct or ls.obj_concepts:
        return True
    if p.distinct or p.head_concepts or p.making:
        return False
    return len(ls.tokens) >= PROVEN_TOKEN_MIN


def _terms_text(scored: list[_LineScore], proven: bool = False) -> str:
    seen: list[str] = []
    for ls in scored:
        terms = (ls.obj_concepts + ls.distinct) if proven else (ls.concepts + ls.distinct + ls.making + ls.tokens)
        for t in terms:
            if t not in seen and not any(t in o for o in seen):
                seen.append(t)
    return ", ".join(seen[:NOTE_TERMS])


def diagnose_signal(signal: Signal, posting: Posting, materials: Materials, baseline: Baseline) -> Diagnosis:
    p = _profile(signal, posting, baseline)
    scored = [_score_line(ln.line_id, ln.text, p, baseline) for ln in materials.lines
              if not is_label_line(ln.text)]
    scored = [s for s in scored if s.score > 0 or s.obj_concepts]
    scored.sort(key=lambda s: (-s.score, s.line_id))

    proven = [s for s in scored if _is_proven(s, p)]
    if proven:
        top = proven[:MAX_LINES]
        rest = [s for s in scored if s not in top and s.score >= PARTIAL_MIN]
        lines = (top + rest)[:MAX_LINES]
        terms = _terms_text(top, proven=True) or _terms_text(top)
        return Diagnosis(
            signal_id=signal.signal_id,
            verdict="proven",
            line_ids=[s.line_id for s in lines],
            note=f"신호의 핵심({terms})을 직접 만들거나 다룬 행동·성과가 내 자료에 나와요.",
            focus=terms,
        )

    partial = [s for s in scored if s.score >= PARTIAL_MIN]
    if partial:
        top = partial[:MAX_LINES]
        terms = _terms_text(top)
        key = ", ".join(p.key_terms()[:NOTE_TERMS])
        if any(s.concepts or s.making for s in top) and (p.head_concepts or p.making):
            why = f"관련 말은 나오지만, 이 신호의 핵심({key})을 직접 만들거나 운영한 결과로는 읽히지 않아요."
        elif any(s.distinct for s in top):
            why = "핵심 용어는 겹치지만 만들거나 개선한 행동·성과 표현이 없어요."
        elif key:
            why = f"관련 주제는 있지만 이 신호의 핵심({key})은 나오지 않아요."
        else:
            why = "관련 주제는 있지만 직접 해 본 결과로는 읽히지 않아요."
        lead = f"일부만 맞아요. 겹치는 개념: {terms}." if terms else "일부만 맞아요."
        return Diagnosis(
            signal_id=signal.signal_id,
            verdict="partial",
            line_ids=[s.line_id for s in top],
            note=lead,
            gap=why,
            focus=terms,
        )

    key = ", ".join(p.key_terms()[:NOTE_TERMS])
    note = "내 자료에서 이 신호와 겹치는 줄을 찾지 못했어요."
    gap = f"공고 쪽 핵심: {key}. 다뤄 본 적이 있으면 자료에 한 줄 적어 보세요." if key else ""
    return Diagnosis(signal_id=signal.signal_id, verdict="missing", line_ids=[], note=note, gap=gap)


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
