"""공고와 대화 (PRD F6): 질문 → 관련 문장 검색 → 근거 문장 ID가 붙은 짧은 답. 결정적, LLM 없음.

검색 (retrieve)
- 질문에서 의도 낱말(기술 스택·우대·업무·자격·근무 형태·회사 소개)과 질문 어미를 걷어 내고
  content_tokens(한글은 ko_stem 줄기)로 질의 용어를 만든다.
- 점수 = BM25 (용어가 문장에 부분 문자열로 있으면 적중, idf 는 문장 수 기준)
         + 글자쌍(bigram) 겹침 보조 (겹침 2개 이상·계수 0.3 이상일 때 2×계수)
         + 의도 섹션 가산: 의도가 가리키는 섹션 문장에 INTENT_BOOST 를 더한다 (스택 의도는 영문 기술명이
           있는 문장만). 질문에 내용어가 없어도("우대 사항이 뭐야?") 의도 섹션 문장이 후보가 된다.
         × 고유 문장 1.08
- 점수가 FOUND_MIN 미만이면 found=False.
답 (answer): 짧은 틀 문장 + 근거가 있는 섹션 이름. 문장 본문은 넣지 않는다 (화면이 ID로 그린다).
"""
from __future__ import annotations

import math
import re

from jdlens.engine.baseline import has_hangul, normalize
from jdlens.engine.classify import content_tokens, strip_bullet
from jdlens.engine.signals import topic_units
from jdlens.models import SECTION_LABELS, ChatAnswer, Posting, SentenceJudgement

K1 = 1.5
B = 0.75
FOUND_MIN = 1.2
INTENT_BOOST = 1.6
UNIQUE_MULT = 1.08
BIGRAM_MIN_SHARED = 2
BIGRAM_MIN_COEFF = 0.3
BIGRAM_WEIGHT = 2.0
MAX_EVIDENCE = 3
RELATIVE_MIN = 0.4  # 최고 점수 대비 이 비율 미만인 문장은 근거에서 뺀다

NOT_FOUND = (
    "공고에서 관련 내용을 찾지 못했어요. 공고에 없는 내용은 추측하지 않아요. "
    "다른 표현으로 묻거나 '우대 사항', '주요 업무'처럼 공고 항목으로 물어봐 주세요."
)

# (이름, 질문 패턴, 가리키는 섹션, 틀 문장)
_INTENTS: list[tuple[str, re.Pattern[str], tuple[str, ...], str]] = [
    ("stack", re.compile(r"기술 ?스택|스택|tech ?stack|\bstack\b|사용하는 기술|쓰는 기술|어떤 기술|툴|tools?\b", re.I),
     ("duties", "required", "preferred"), "공고에 나온 기술·도구와 관련된 내용을 찾았어요."),
    ("preferred", re.compile(r"우대|preferred|nice[- ]to[- ]have|plus\b", re.I),
     ("preferred",), "우대 사항과 관련된 내용을 찾았어요."),
    ("duties", re.compile(r"주요 ?업무|업무|하는 ?일|담당|역할|duties|responsibilit", re.I),
     ("duties",), "맡게 될 업무와 관련된 내용을 찾았어요."),
    ("required", re.compile(r"자격|필수|요건|지원 ?조건|required|qualification|requirement", re.I),
     ("required",), "지원 자격과 관련된 내용을 찾았어요."),
    ("employment", re.compile(r"인턴|근무|고용|정규직|계약직|채용 ?형태|근무지|재택|출근|full[- ]?time|intern|remote|employment", re.I),
     ("etc", "intro"), "근무·고용 형태와 관련된 내용을 찾았어요."),
    ("company", re.compile(r"회사|팀 ?소개|어떤 ?팀|무슨 ?팀|조직|company|about|\bteam\b", re.I),
     ("intro",), "회사·팀 소개와 관련된 내용을 찾았어요."),
]
# 질의 용어에서 뺄 질문 어미·일반 질문어
_QUESTION_NOISE = re.compile(
    r"(나요|인가요|가요|예요|이에요|에요|세요|줘요?|까요|할까|있어요|어때요|뭐야|뭔가요|무엇|어떤|어떻게|"
    r"알려|궁금|말해|설명)$"
)
_QUESTION_WORDS = {"공고", "이", "그", "무엇", "뭐", "어디", "언제", "누가", "얼마", "어떤", "관련", "내용", "대해", "대한"}
_TERM_SPLIT = re.compile(r"[^\w+#/\-]+")


def _intents(question: str) -> list[tuple[str, tuple[str, ...], str]]:
    return [(n, secs, frame) for n, pat, secs, frame in _INTENTS if pat.search(question)]


def _query_terms(question: str) -> list[str]:
    q = question
    for _, pat, _, _ in _INTENTS:
        q = pat.sub(" ", q)
    terms: list[str] = []
    for tok in content_tokens(q):
        if tok in _QUESTION_WORDS or _QUESTION_NOISE.search(tok):
            continue
        if tok not in terms:
            terms.append(tok)
    return terms


def _tf(term: str, low: str) -> int:
    if has_hangul(term):
        return low.count(term)
    return len(re.findall(r"(?<![a-z0-9])" + re.escape(term), low))


def _has_latin_tech(text: str) -> bool:
    return re.search(r"[A-Za-z][A-Za-z0-9+#.\-]{1,}", text) is not None


def _scores(
    question: str, posting: Posting, judgements: list[SentenceJudgement] | None
) -> dict[str, float]:
    sents = posting.sentences
    if not sents:
        return {}
    jmap = {j.sent_id: j for j in (judgements or [])}
    intents = _intents(question)
    boost_secs: set[str] = set()
    stack = False
    for name, secs, _ in intents:
        boost_secs |= set(secs)
        stack = stack or name == "stack"
    terms = _query_terms(question)

    lows = [normalize(strip_bullet(s.text)) for s in sents]
    lens = [max(1, len(content_tokens(s.text))) for s in sents]
    avg = sum(lens) / len(lens)
    n = len(sents)
    q_units = topic_units(" ".join(terms)) if terms else set()

    idf: dict[str, float] = {}
    for t in terms:
        df = sum(1 for low in lows if _tf(t, low) > 0)
        idf[t] = math.log(1 + (n - df + 0.5) / (df + 0.5))

    out: dict[str, float] = {}
    for s, low, dl in zip(sents, lows, lens):
        score = 0.0
        for t in terms:
            tf = _tf(t, low)
            if tf:
                score += idf[t] * tf * (K1 + 1) / (tf + K1 * (1 - B + B * dl / avg))
        if q_units:
            su = topic_units(s.text)
            inter = len(q_units & su)
            if su and inter >= BIGRAM_MIN_SHARED:
                coeff = inter / min(len(q_units), len(su))
                if coeff >= BIGRAM_MIN_COEFF:
                    score += BIGRAM_WEIGHT * coeff
        if s.section in boost_secs and (not stack or s.section == "intro" or _has_latin_tech(s.text)):
            score += INTENT_BOOST
        j = jmap.get(s.sent_id)
        if j is not None and j.cls == "unique":
            score *= UNIQUE_MULT
        if score > 0:
            out[s.sent_id] = score
    return out


def _ranked(
    question: str, posting: Posting, judgements: list[SentenceJudgement] | None
) -> list[tuple[str, float]]:
    order = {s.sent_id: i for i, s in enumerate(posting.sentences)}
    sc = _scores(question, posting, judgements)
    return sorted(sc.items(), key=lambda kv: (-kv[1], order[kv[0]]))


def retrieve(
    question: str,
    posting: Posting,
    judgements: list[SentenceJudgement] | None,
    k: int = 4,
) -> list[str]:
    """관련 문장 ID를 점수 순으로 최대 k개 (점수가 FOUND_MIN 미만이면 제외)."""
    return [sid for sid, sc in _ranked(question, posting, judgements) if sc >= FOUND_MIN][: max(0, k)]


def answer(
    question: str, posting: Posting, judgements: list[SentenceJudgement] | None
) -> ChatAnswer:
    ranked = [(sid, sc) for sid, sc in _ranked(question, posting, judgements) if sc >= FOUND_MIN]
    if not ranked:
        return ChatAnswer(question=question, answer=NOT_FOUND, sent_ids=[], found=False)
    best = ranked[0][1]
    ids = [sid for sid, sc in ranked if sc >= best * RELATIVE_MIN][:MAX_EVIDENCE]
    smap = {s.sent_id: s.section for s in posting.sentences}
    secs: list[str] = []
    for sid in ids:
        label = SECTION_LABELS[smap[sid]]
        if label not in secs:
            secs.append(label)
    intents = _intents(question)
    frame = intents[0][2] if intents else "질문과 가장 관련 있는 내용을 공고에서 찾았어요."
    where = ", ".join(f"'{s}'" for s in secs)
    text = f"{frame} 근거 문장은 {where} 항목에 있어요. 아래 문장을 확인해 주세요."
    return ChatAnswer(question=question, answer=text, sent_ids=ids, found=True)
