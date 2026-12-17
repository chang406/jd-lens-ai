"""신호 (PRD F3): 고유 문장을 주제로 묶고, 코드 규칙(PRD §5.1)으로 강도를 계산한다.

묶기 (결정적, 평균 연결 군집 — group_unique)
- 대상: 판정이 unique 인 문장만. 그래서 신호의 근거 문장이 전부 공통일 수 없다 (V4).
- 두 문장을 같은 주제로 보는 경우 (하나라도 맞으면 연결):
    1. 주제 글자쌍(bigram) Jaccard ≥ 0.20
    2. 주제 글자쌍 겹침 계수(|A∩B| / min(|A|,|B|)) ≥ 0.40 이고 겹친 글자쌍이 3개 이상
       (짧은 우대 문장이 긴 업무 문장의 일부를 반복하는 경우를 잡는다)
    3. 같은 환경·제약 / 도메인 / 기준선 밖 기술 값을 공유 (예: 둘 다 tech:Kueue)
    4. 같은 산출물을 만드는 일(making 의 산출물 단어가 같음)이고 Jaccard ≥ 0.08
  주제 글자쌍: 문장을 낱말로 나눠 조사·어미와 일반어(경험·운영·개발 …)를 뺀 뒤, 낱말마다 글자쌍.
  영문 낱말은 통째로 하나의 원소. 섹션을 가리지 않고 묶는다 → 섹션 반복 가점의 근거.
  강조어·가치 표현이 있는 문장은 강조가 걸린 절(value_clause)만 주제로 본다.
- 두 묶음은 서로 연결된 문장 쌍이 절반 이상이고 합친 크기가 5 이하일 때만 합친다 (사슬 방지).
- 그 뒤에도 혼자 남은 강조·가치 문장은 핵심 절의 내용 줄기가 다른 섹션 문장과 2개 이상 겹치거나,
  1개 겹치고 그 줄기가 상대 문장의 산출물 제작 근거이면(value_link) 그 문장의 묶음에 붙는다.

강도 (score_group, 조건마다 그룹당 한 번)
  emphasis +3  강조어          position +2  intro·duties 에 있음
  making   +2  산출물 제작     repeat   +2  2개 이상 섹션에 걸침
  specific +1  환경·제약·도메인·기준선 밖 기술   preferred_only +1  우대 사항에만 있음
  6점 이상 strong, 3~5 medium, 2 이하는 버린다.

ID: 점수 내림차순, 같으면 공고에서 먼저 나온 신호가 앞. S1, S2 …
이름: 그룹에서 candidate_score 가 가장 높은 문장(같으면 강조어가 있는 문장 > 주요 업무 > 요건·우대 > 소개,
      그다음 앞 문장)에서
      핵심 구절을 뽑아 24자 이내로 (아래 '이름' 절). 자른 문장이 아니라 근거 값(기술·환경·도메인)과
      산출물·끝 명사구로 만든 짧은 구절이다. 예: "Kueue 기반 GPU 자원 오케스트레이션".
"""
from __future__ import annotations

import functools
import re

from jdlens.engine.baseline import Baseline, has_hangul, normalize
from jdlens.engine.classify import (
    SPECIFIC_KINDS,
    content_tokens,
    ko_stem,
    strip_bullet,
    tag_kind,
    tag_value,
)
from jdlens.engine.tier import signal_tier
from jdlens.models import Posting, Sentence, SentenceJudgement, Signal

STRONG_MIN = 6
MEDIUM_MIN = 3
NAME_MAX = 24

JACCARD_MIN = 0.20
OVERLAP_MIN = 0.40
OVERLAP_SHARED_MIN = 3
MAKING_JACCARD_MIN = 0.08
LINK_RATIO_MIN = 0.5
MAX_GROUP = 5

# 주제 비교에서 빼는 일반어 (줄기 기준)
_TOPIC_STOP = {
    "경험", "있으신", "있는", "분", "위한", "위해", "및", "등", "대한", "관련", "이해", "능력", "역량",
    "지식", "기반", "활용", "사용", "환경", "업무", "수행", "담당", "통해", "수", "것", "하는", "합니다",
    "등의", "또는", "이상", "가능한", "우대", "경우", "다양한", "여러", "함께", "같은", "주요", "기술",
    "운영", "개발", "구축", "관리", "본", "해본", "있습니다", "생각", "중요하게", "가장", "반드시", "핵심",
    "experience", "with", "and", "the", "for", "of", "in", "to", "a", "an", "or", "our", "we", "you",
    "팀은", "팀이", "팀의", "분을", "분이", "것을", "것이", "일을",
}


# ---------------- 점수 ----------------

def _kinds(j: SentenceJudgement) -> set[str]:
    return {tag_kind(t) for t in j.specifics}


def score_group(
    posting: Posting,
    judgements: list[SentenceJudgement],
    sent_ids: list[str],
    baseline: Baseline,
) -> tuple[int, dict[str, int]]:
    """PRD §5.1 강도 규칙. 조건마다 그룹당 한 번만 센다.

    **고유(unique) 판정 문장만** 센다 (V4). 정보·공통 문장을 묶음에 넣어 위치·반복 점수를
    부풀릴 수 없다. 고유 문장이 하나도 없으면 (0, {}).
    """
    jmap = {j.sent_id: j for j in judgements}
    smap = {s.sent_id: s for s in posting.sentences}
    unique_ids = [i for i in sent_ids if i in smap and i in jmap and jmap[i].cls == "unique"]
    sents = [smap[i] for i in unique_ids]
    kinds: set[str] = set()
    for i in unique_ids:
        kinds |= _kinds(jmap[i])
    sections = {s.section for s in sents}
    bd: dict[str, int] = {}
    if "emphasis" in kinds:
        bd["emphasis"] = 3
    if sections & {"intro", "duties"}:
        bd["position"] = 2
    if "making" in kinds:
        bd["making"] = 2
    if len(sections) >= 2:
        bd["repeat"] = 2
    if kinds & set(SPECIFIC_KINDS):
        bd["specific"] = 1
    if sections and sections == {"preferred"}:
        bd["preferred_only"] = 1
    return sum(bd.values()), bd


def candidate_score(sentence: Sentence, judgement: SentenceJudgement, baseline: Baseline) -> int:
    """문장 하나를 신호 후보로 볼 때의 점수 (섹션 반복 제외). unique 가 아니면 0."""
    if judgement.cls != "unique":
        return 0
    kinds = _kinds(judgement)
    score = 0
    if "emphasis" in kinds:
        score += 3
    if sentence.section in ("intro", "duties"):
        score += 2
    if "making" in kinds:
        score += 2
    if kinds & set(SPECIFIC_KINDS):
        score += 1
    if sentence.section == "preferred":
        score += 1
    return score


def level_of(score: int) -> str | None:
    if score >= STRONG_MIN:
        return "strong"
    if score >= MEDIUM_MIN:
        return "medium"
    return None


# ---------------- 주제 유사도 ----------------

@functools.lru_cache(maxsize=4096)
def _topic_units_cached(text: str) -> frozenset[str]:
    return frozenset(_topic_units(text))


def topic_units(text: str) -> set[str]:
    return set(_topic_units_cached(text))


def _topic_units(text: str) -> set[str]:
    t = normalize(strip_bullet(text))
    t = re.sub(r"[^\w\s+#\-]", " ", t)
    units: set[str] = set()
    for raw in t.split():
        if has_hangul(raw):
            tok = ko_stem(raw)
            if tok in _TOPIC_STOP or len(tok) < 2:
                continue
            for k in range(len(tok) - 1):
                units.add(tok[k : k + 2])
        else:
            if raw in _TOPIC_STOP or len(raw) < 2 or raw.isdigit():
                continue
            units.add(raw)
    return units


def _anchor_values(j: SentenceJudgement) -> set[str]:
    return {tag_value(t).lower() for t in j.specifics if tag_kind(t) in SPECIFIC_KINDS}


def _making_objects(j: SentenceJudgement) -> set[str]:
    return {tag_value(t).split("+", 1)[0] for t in j.specifics if tag_kind(t) == "making"}


def similar(a_text: str, a_j: SentenceJudgement, b_text: str, b_j: SentenceJudgement) -> bool:
    ua, ub = _topic_units_cached(a_text), _topic_units_cached(b_text)
    inter = len(ua & ub)
    union = len(ua | ub)
    jac = inter / union if union else 0.0
    if jac >= JACCARD_MIN:
        return True
    small = min(len(ua), len(ub))
    if small and inter >= OVERLAP_SHARED_MIN and inter / small >= OVERLAP_MIN:
        return True
    if _anchor_values(a_j) & _anchor_values(b_j):
        return True
    if _making_objects(a_j) & _making_objects(b_j) and jac >= MAKING_JACCARD_MIN:
        return True
    return False


# ---------------- 이름 ----------------
# 기본 모드 이름은 문장을 자른 것이 아니라 "핵심 구절"이다 (NAME_MAX 자 이내).
#   1. 머리말 떼기: 글머리표, "2026년 현재," 같은 시간 표현, 맨 앞 주어("○○은/는", "저희 팀은").
#   2. 본문 고르기: "제목 — 설명" / "제목: 설명" 형식이면 제목. 대조 표현이면 "아니라," 뒤.
#      아니면 쉼표로 나눈 절 가운데 고유 근거 값(기술·환경·도메인·산출물)이 가장 많은 절 (같으면 뒤 절).
#   3. 서술어 떼기: "~경험이 있으신 분", "~합니다", "~것을 가장 중요하게 생각합니다" 등.
#   4. 압축: "A 및 B" → "A·B", "A하고 B" → "A·B", "X를 Y하는 Z" → "X Y Z", 마지막 목적격 조사 제거.
#   5. 그래도 길면 "근거 값 구절 + 끝 명사구"로 줄인다 (한국어는 핵심 명사구가 절 끝에 온다).
#      근거 값이 이름에 없으면 앞에 붙인다.

_NAME_TAILS = [
    r"\s*(?:하는\s*)?것을\s*(?:가장\s*)?중요하게\s*(?:생각|여기)(?:합니다|하는|한다)?",
    r"\s*[을를]?\s*(?:가장\s*)?중요하게\s*(?:생각|여기)(?:합니다|하는|한다)?",
    r"\s*경험(?:이|을)?\s*(?:있으신|있는|보유하신|가지신|하신)\s*분",
    r"\s*(?:할\s*)?수\s*있는\s*분",
    r"\s*(?:에\s*)?(?:능숙한|익숙한|가능하신|하신|있으신)\s*분",
    r"\s+분",
    r"\s*(?:해\s*)?본\s*경험",
    r"\s+본",
    r"\s*경험\s*우대",
    r"\s*우대(?:합니다)?",
    r"\s*경험",
    r"\s*(?:에\s*대한\s*)?(?:깊은\s*|깊이\s*있는\s*)?(?:이해|지식)",
    r"\s*(?:하는\s*)?것",
    r"\s*(?:합니다|입니다|됩니다|해요|한다|하기)",
    r"\s*(?:하고|하며)\s*있(?:습니다|다)",
]
_EN_HEADS = [
    r"(?:strong\s+|solid\s+|deep\s+|proven\s+|hands-on\s+)?experience\s+(?:with|in|of|on)?\s*",
    r"(?:strong\s+)?(?:familiarity|proficiency|knowledge|understanding)\s+(?:with|of|in)\s+",
    r"ability\s+to\s+",
    r"you\s+will\s+",
]
_EN_DROP = {"a", "an", "the"}
_EN_WEAK_END = {"that", "which", "for", "with", "of", "to", "and", "or", "in", "on", "at", "by", "across"}
_LEAD_TIME = re.compile(
    r"^(?:(?:19|20)\d{2}\s*년(?:\s*\d{1,2}\s*월)?\s*(?:현재|부터|에는|에|기준)?|현재|지금|올해|최근|요즘)\s*,?\s+"
)
_TITLE = re.compile(r"^(?P<head>[^—–:：]{2,24}?)\s*(?:—|–|:|：)\s+(?P<body>.{6,})$")
_CONTRAST_SPLIT = re.compile(r"(?<!만)(?:것이|것은|게|이|가)\s*아니라\s*,?\s*|것보다(?:는)?\s+|보다는\s+")
_VERBISH_STEM = tuple("하되있없이않주보드나오가받만아")
# 절 경계로 보는 낱말 끝 (끝 명사구를 모을 때 여기서 멈춘다)
_BOUNDARY_END = re.compile(r"(?:는|은|으로|로|에서|에|하고|하며|하여|해서|고|며|여|면|한|된|던|를|을)$")


def _strip_head(t: str, anchors: list[str], section: str) -> str:
    t = _LEAD_TIME.sub("", t).strip()
    words = t.split()
    if section != "intro" and not (words and words[0] in ("저희", "우리", "당사")):
        return t
    # 맨 앞 주어(회사·팀 이름 + 은/는)는 이름에 필요 없다. 근거 값이 들어 있으면 남긴다.
    for k in range(min(3, len(words) - 1)):
        w = words[k].rstrip(",")
        if w.endswith(("은", "는")) and len(w) >= 2 and not w[:-1].endswith(_VERBISH_STEM):
            head = " ".join(words[: k + 1])
            if not any(a.lower() in head.lower() for a in anchors):
                t = " ".join(words[k + 1 :]).lstrip(", ")
            break
        if not has_hangul(w) and k == 0:
            continue
        if w not in ("저희", "우리", "당사"):
            break
    return t.strip()


def _trim_tail(t: str) -> str:
    t = re.sub(r"[.!?。…]+$", "", t).strip()
    changed = True
    while changed:
        changed = False
        for pat in _NAME_TAILS:
            t2 = re.sub(pat + r"\s*$", "", t).strip(" ,·")
            if t2 != t and len(t2) >= 4:
                t, changed = t2, True
    t = re.sub(r"(\S+)는\s*것이\s*목표$", r"\1기", t)  # 끌어올리는 것이 목표 → 끌어올리기
    t = re.sub(r"\s*(?:할\s*)?수\s*있어야$", "", t).strip()
    t = re.sub(r"\s+(?:일|것)[을이]?\s*(?:맡|담당)?$", "", t).strip()  # "줄이는 일을 (맡습니다)"
    # "만듭니다", "높입니다"처럼 어간을 되살리기 어려운 서술어는 낱말째 뺀다.
    words = t.split()
    if len(words) >= 3 and re.search(r"(?:ㅂ|습)?니다$", words[-1]):
        t = " ".join(words[:-1])
    return t.strip(" ,·")


def _compress(t: str) -> str:
    t = re.sub(r"\s+및\s+", "·", t)
    t = re.sub(r"\s*\(([^)]*)\)", "", t) if len(t) > NAME_MAX else t  # 괄호 풀이는 길 때만 뺀다
    t = re.sub(r"(\S+?)[을를]\s+(\S+?)하는\s", r"\1 \2 ", t)  # 비용을 추적하는 도구 → 비용 추적 도구
    t = re.sub(r"(\S+?)하고\s+(\S+)$", r"\1·\2", t)  # 설치하고 운영 → 설치·운영
    t = re.sub(r"(\S+?)[을를]\s+(\S+)$", r"\1 \2", t)  # 도구를 개발 → 도구 개발
    t = re.sub(r"(\S{2,}?)[을를]$", r"\1", t)
    # 끝 동사 활용형을 명사로: 만들어 → 제작, 정리해 → 정리, 생각하는 → 생각, 책임지는 → 책임지기
    t = re.sub(r"(?<=\s)([가-힣]{2,}?)하는$", r"\1", t)
    t = re.sub(r"(?<=\s)([가-힣]+?[^하되있없])는$", r"\1기", t)
    t = re.sub(r"(?<=\s)(?:만들어|만든|만들기|만들)$", "제작", t)
    t = re.sub(r"(?<=\s)([가-힣]{2,}?)(?:해|하여|한)$", r"\1", t)
    t = re.sub(r"\s+(?:등|등의)\s+", " ", t)
    return re.sub(r"\s+", " ", t).strip(" ,·-")


def _anchor_list(judgement: SentenceJudgement) -> list[str]:
    out: list[str] = []
    for kind in ("tech", "context", "domain"):
        for t in judgement.specifics:
            if tag_kind(t) == kind and tag_value(t) not in out:
                out.append(tag_value(t))
    return out


def _making_pairs(judgement: SentenceJudgement) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for t in judgement.specifics:
        if tag_kind(t) == "making" and "+" in tag_value(t):
            obj, verb = tag_value(t).split("+", 1)
            out.append((obj, verb))
    return out


_CONNECTIVE = re.compile(r"(?<=[가-힣])((?:하고|하며|하여|해서|하면서)\s+)")


def _split_connectives(part: str) -> list[str]:
    """'A를 운영하고 B를 줄이는 일을 맡습니다' → ['A를 운영', 'B를 줄이는 일을 맡습니다'].
    한 낱말뿐인 뒤 조각('설치하고 운영합니다'의 '운영합니다')은 앞 조각에 다시 붙인다."""
    bits = _CONNECTIVE.split(part)
    out: list[str] = [bits[0]]
    for k in range(1, len(bits) - 1, 2):
        conn, nxt = bits[k], bits[k + 1]
        if len(nxt.split()) <= 1:
            out[-1] = out[-1] + conn + nxt
        else:
            out.append(nxt)
    return [o.strip() for o in out if o.strip()]


def _pick_clause(t: str, keys: list[str]) -> str:
    parts = [p.strip() for p in re.split(r"\s*[,，;]\s*|\s+[—–]\s+", t) if p.strip()]
    parts = [c for p in parts for c in _split_connectives(p)]
    if len(parts) <= 1:
        return t
    best, best_score = parts[-1], -1
    for p in parts:
        sc = sum(3 for k in keys if k.lower() in p.lower())
        sc += 1 if len(p) >= 8 else 0
        if sc >= best_score:
            best, best_score = p, sc
    return best


def _anchor_phrase(words: list[str], anchor: str) -> tuple[str, int] | None:
    """근거 값이 든 낱말과 (짧은 명사·'기반'이 뒤따르면) 다음 낱말까지. (구절, 끝 인덱스)"""
    low = anchor.lower()
    for i, w in enumerate(words):
        if low in w.lower():
            phrase = re.sub(r"(?:의|와|과|을|를|에|에서|으로|로|이|가)$", "", w) if has_hangul(w) else w
            phrase = phrase if phrase.lower().endswith(low) or not has_hangul(w) else w
            end = i
            nxt = words[i + 1] if i + 1 < len(words) else ""
            if phrase == w and nxt and (nxt == "기반" or (has_hangul(nxt) and len(nxt) <= 4)):
                nxt_core = re.sub(r"(?:의|에|에서|와|과)$", "", nxt)
                phrase, end = f"{w} {nxt_core}", i + 1
            return phrase, end
    return None


_VERB_NOUN = {
    "만들": "제작", "만드": "제작", "만들어": "제작", "제작": "제작", "작성": "작성", "개발": "개발",
    "구축": "구축", "구현": "구현", "정리": "정리", "남기": "정리", "남겨": "정리", "표준화": "표준화",
    "자동화": "자동화", "설계": "설계", "공유": "공유",
}
# 낱말 끝 조사. 이·가·와·과는 명사 끝 글자와 헷갈려(평가, 결과) 떼지 않는다.
_PARTICLE = re.compile(r"(?:을|를|의|에서|으로|에|로)$")
_MODIFIER_STOP = re.compile(r"(?:하는|하고|하며|하여|해서|해|한|된|던|되는|있는|고|며|면|는|은)$")


def _strip_particle(w: str) -> str:
    if not has_hangul(w):
        return w
    w2 = _PARTICLE.sub("", w)
    return w2 if len(w2) >= 2 else w


def _making_phrase(words: list[str], obj: str, verb: str) -> str:
    """'모델 평가 결과를 리포트로 정리' + (리포트, 정리) → '모델 평가 결과 리포트 정리'."""
    vn = _VERB_NOUN.get(verb, verb if has_hangul(verb) else "")
    idx = next((i for i, w in enumerate(words) if obj.lower() in w.lower()), None)
    if idx is None:
        return f"{obj} {vn}".strip()
    # 산출물 뒤에 오는 제작 동사를 먼저 쓴다 ("자동화 스크립트로 만들어" → 제작)
    for w in words[idx + 1 : idx + 4]:
        stem = next((k for k in _VERB_NOUN if w.startswith(k)), None)
        if stem:
            vn = _VERB_NOUN[stem]
            break
    mods: list[str] = []
    for w in reversed(words[max(0, idx - 3) : idx]):
        if _MODIFIER_STOP.search(w) or not has_hangul(w) and len(w) > 12:
            break
        mods.insert(0, _strip_particle(w))
    obj_word = _strip_particle(words[idx])
    if has_hangul(obj) and obj in obj_word:  # "도구들로" → "도구"
        obj_word = obj_word[: obj_word.index(obj) + len(obj)]
    used = " ".join(mods + [obj_word])
    return " ".join(mods + [obj_word] + ([vn] if vn and vn not in used else []))


_DANGLING = {"기반", "및", "등", "위한", "통한", "활용한", "이상", "또는", "·"}


def _end_np(words: list[str], budget: int) -> list[str]:
    """절 끝 명사구 (조사를 떼고, 예산 안에서 최대 4낱말)."""
    tail: list[str] = []
    for w in reversed(words):
        w2 = _strip_particle(w) if tail else w
        cand = [w2] + tail
        if len(" ".join(cand)) > budget or len(cand) > 4:
            break
        if tail and _MODIFIER_STOP.search(w):
            break
        tail = cand
    while len(tail) > 1 and tail[0] in _DANGLING:
        tail = tail[1:]
    return tail


def _join_fit(parts: list[str]) -> str:
    out: list[str] = []
    for p in parts:
        if not p or any(p in q for q in out):
            continue
        if out and len(" ".join(out + [p])) > NAME_MAX:
            continue
        out.append(p)
    return " ".join(out)


def _arrow_chain(core: str) -> str:
    """'고객 문의를 분류 → 문서화 → 도구화 → 서비스 반영으로 연결하는 흐름' → '문의 분류→문서화→도구화→서비스 반영'."""
    segs = [x.split() for x in re.split(r"\s*(?:→|->|⇒|>)\s*", core)]
    if len(segs) < 3 or any(not x for x in segs):
        return ""
    out: list[str] = []
    for k, ws in enumerate(segs):
        if k == 0:
            ws = ws[-2:]
        elif k == len(segs) - 1:
            keep: list[str] = []
            for w in ws[:2]:
                keep.append(w)
                if _PARTICLE.search(w) or _MODIFIER_STOP.search(w):
                    break
            ws = keep
        out.append(" ".join(_strip_particle(w) for w in ws))
    name = "→".join(out)
    return name if len(name) <= NAME_MAX else ""


def _fit(core: str, anchors: list[str], making: list[tuple[str, str]]) -> str:
    """core 를 NAME_MAX 안으로: 근거 값 구절 + (산출물 제작 구절 또는 끝 명사구)."""
    chain = _arrow_chain(core)
    if chain:
        return chain
    words = core.split()
    anchor = next((a for a in anchors if a.lower() in core.lower()), None)
    ap = _anchor_phrase(words, anchor) if anchor else None
    prefix = ap[0] if ap else (anchors[0] if anchors else "")
    start = ap[1] + 1 if ap else 0
    if making:
        mp = _making_phrase(words, *making[0])
        if prefix and len(prefix) + 1 + len(mp) > NAME_MAX:
            mp = _making_phrase([], *making[0])
        name = _join_fit([prefix, mp]) if prefix.lower() not in mp.lower() else mp
    else:
        budget = NAME_MAX - (len(prefix) + 1 if prefix else 0)
        name = _join_fit([prefix, " ".join(_end_np(words[start:], budget))])
    return name if name else _truncate(core, NAME_MAX)


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    sp = cut.rfind(" ")
    if sp >= limit // 2:
        cut = cut[:sp]
    return cut.rstrip(" ,·-") + "…"


def _english_name(t: str) -> str:
    for pat in _EN_HEADS:
        t2 = re.sub(r"^" + pat, "", t, flags=re.IGNORECASE)
        if t2 != t and len(t2) >= 4:
            t = t2[:1].upper() + t2[1:]
            break
    words = [w for w in t.split() if w.lower() not in _EN_DROP]
    out: list[str] = []
    for w in words:
        if len(" ".join(out + [w])) > NAME_MAX:
            break
        out.append(w)
    while len(out) > 1 and out[-1].lower().strip(",") in _EN_WEAK_END:
        out.pop()
    return " ".join(out).rstrip(" ,") if out else _truncate(t, NAME_MAX)


# 같은 후보 점수면 이름은 주요 업무 문장에서 딴다 (소개 문장은 회사 이야기가 섞이기 쉽다).
_NAME_SECTION_RANK = {"duties": 3, "required": 2, "preferred": 2, "intro": 1}


# "X 등 Y를 활용해 …": 도구를 **쓴** 일이다. 이름이 "Y 개발"이 되지 않게 "X·Y 활용"으로 짓는다.
_USED_CLAUSE = re.compile(
    r"^(?P<obj>.{2,80}?)\s*[을를]\s*(?:활용|사용|이용)(?:해|하여|해서|하고|하며)(?:\s|$)"
)


def _used_name(t: str, anchors: list[str]) -> str:
    m = _USED_CLAUSE.match(t)
    if not m:
        return ""
    obj = m.group("obj").strip(" ,")
    obj = re.sub(r"\s*[,，]\s*", "·", obj)
    obj = re.sub(r"\s+(?:등|등의|같은)(?=\s|$)", "", obj).strip()
    name = f"{obj} 활용"
    if len(name) <= NAME_MAX:
        return name
    words = obj.split()
    tail = " ".join(words[-2:])
    present = [a for a in anchors if a.lower() in obj.lower() and a.lower() not in tail.lower()]
    for k in (2, 1, 0):
        head = "·".join(present[:k])
        cand = f"{head} {tail} 활용".strip()
        if len(cand) <= NAME_MAX:
            return cand
    return _truncate(name, NAME_MAX)


def name_signal(sentence: Sentence, judgement: SentenceJudgement) -> str:
    raw = strip_bullet(sentence.text).strip()
    raw = re.sub(r"[`'\"“”‘’]", "", raw)
    anchors = _anchor_list(judgement)
    techs = {tag_value(t) for t in judgement.specifics if tag_kind(t) == "tech"}
    if not has_hangul(raw):
        return _english_name(re.sub(r"[.!?。]+$", "", raw)) or _truncate(raw, NAME_MAX)
    t = _strip_head(raw, anchors, sentence.section)
    m = _TITLE.match(t)
    if m and not has_hangul(m.group("head")) and has_hangul(m.group("body")):
        t, m = m.group("body"), None  # "VPS·Agent: …" 같은 영문 꼬리표는 떼고 본문으로
    if m and has_hangul(m.group("head")) and not re.search(r"(?:니다|다)$", m.group("head")):
        head = _compress(m.group("head").strip())
        body_l = m.group("body").lower()
        has_anchor = any(a.lower() in head.lower() for a in anchors)
        missing = [
            a for a in anchors
            if a.lower() in body_l and a.lower() not in head.lower()
            and (a in techs or not has_anchor)
        ]
        if missing:
            a = missing[0]
            pre = f"{a} 기반" if f"{a.lower()} 기반" in m.group("body").lower() else a
            if len(pre) + 1 + len(head) <= NAME_MAX:
                return f"{pre} {head}"
        if len(head) <= NAME_MAX:
            return head
        t = m.group("body")
    parts = _CONTRAST_SPLIT.split(t)
    if len(parts) > 1 and len(parts[-1]) >= 6:
        t = parts[-1]
    used = _used_name(t, anchors)
    if used:
        return used
    making = _making_pairs(judgement)
    core = _compress(_trim_tail(_pick_clause(t, anchors + [o for o, _ in making])))
    core = core or _compress(_trim_tail(t)) or raw
    missing = [a for a in anchors[:1] if a.lower() not in core.lower()]
    if missing and len(missing[0]) + 1 + len(core) <= NAME_MAX:
        return f"{missing[0]} {core}"
    if len(core) <= NAME_MAX and not missing:
        return core
    return _fit(core, anchors, [m for m in making if m[0].lower() in core.lower()] or making)


# ---------------- 묶기 ----------------

# 강조·가치 문장의 "핵심 절"을 다른 섹션 문장과 잇는 규칙 (value link)
_VALUE_KINDS = ("emphasis", "value")
# 절 경계: 쉼표·세미콜론·대시, 그리고 "~않고 / ~하고 / ~하며 / ~지만" 같은 연결 어미 뒤
_CLAUSE_BOUNDARY = re.compile(
    r"\s*[,，;]\s*|\s+[—–]\s+|(?:(?<=[가-힣])(?:하고|하며|지만|면서)|\s(?:않고|않으며|말고))\s+"
)
# 핵심 절에서 빼는 말 (강조·가치 표현 자체)
_VALUE_STOP = {"가장", "중요하게", "중요", "생각", "반드시", "핵심", "중요한", "중요시", "여기", "추구", "지향"}


def _value_keywords(text_n: str, j: SentenceJudgement) -> list[str]:
    words = [tag_value(t) for t in j.specifics if tag_kind(t) in _VALUE_KINDS and tag_value(t) != "대조"]
    return [w for w in words if w and w in text_n]


def value_clause(sentence: Sentence, j: SentenceJudgement) -> str:
    """강조·가치 문장에서 강조가 걸린 절(무엇을 중시하는가). 강조·가치 근거가 없으면 "".

    - 대조 표현("A가 아니라 B")이면 B 쪽.
    - 강조어·가치 표현이 든 절. 그 절의 내용 줄기가 2개 미만이면 바로 앞 절도 더한다.
    """
    if not _kinds(j) & set(_VALUE_KINDS):
        return ""
    t = normalize(strip_bullet(sentence.text))
    if "value:대조" in j.specifics:
        parts = _CONTRAST_SPLIT.split(t)
        if len(parts) > 1:
            t = parts[-1]
    segs = [x.strip() for x in _CLAUSE_BOUNDARY.split(t) if x and x.strip()]
    if not segs:
        return ""
    keys = _value_keywords(t, j)
    idx = next((k for k, seg in enumerate(segs) if any(w in seg for w in keys)), len(segs) - 1)
    clause = segs[idx]
    if len(_clause_stems(clause)) < 2 and idx > 0:
        clause = segs[idx - 1] + " " + clause
    return clause


def _clause_stems(text: str) -> set[str]:
    return {x for x in content_tokens(text) if x not in _VALUE_STOP and x not in _TOPIC_STOP}


def value_clause_stems(sentence: Sentence, j: SentenceJudgement) -> set[str]:
    return _clause_stems(value_clause(sentence, j))


def _emphasis_topic_text(sentence: Sentence, j: SentenceJudgement) -> str:
    """묶기에서 쓰는 주제 글. 강조어·가치 표현(대조 제외)이 있는 문장은 강조가 걸린 절만 본다.
    ("현장에서 … 끝내지 않고, X 를 가장 중요하게 생각합니다" 의 주제는 X 다.)"""
    if "value:대조" in j.specifics:
        return sentence.text
    return value_clause(sentence, j) or sentence.text


def value_link(
    v: Sentence, v_j: SentenceJudgement, o: Sentence, o_j: SentenceJudgement
) -> bool:
    """강조·가치 문장 v 의 핵심 절이 다른 섹션 문장 o 와 같은 일을 말하는가.

    - 핵심 절 줄기와 o 의 내용 줄기가 2개 이상 겹치거나,
    - 1개 겹치는데 그 줄기가 o 의 산출물 제작 근거(산출물 단어나 제작 동사)에 들어 있으면 연결.
    같은 섹션 문장은 잇지 않는다 (섹션 반복을 근거로 삼는 규칙이라서).
    """
    if v.section == o.section:
        return False
    key = value_clause_stems(v, v_j)
    if not key:
        return False
    shared = key & set(content_tokens(o.text))
    if len(shared) >= 2:
        return True
    if len(shared) == 1:
        stem = next(iter(shared))
        making_words: set[str] = set()
        for t in o_j.specifics:
            if tag_kind(t) == "making":
                making_words |= set(tag_value(t).split("+"))
        return stem in making_words
    return False


def _strength(a_text: str, b_text: str) -> float:
    ua, ub = _topic_units_cached(a_text), _topic_units_cached(b_text)
    union = len(ua | ub)
    return len(ua & ub) / union if union else 0.0


def group_unique(posting: Posting, judgements: list[SentenceJudgement]) -> list[list[str]]:
    """unique 문장을 주제로 묶는다. 각 그룹은 공고 순서, 그룹 목록은 첫 문장 순서.

    1. 연결: similar() 로 문장 쌍의 연결 여부를 정한다.
    2. 평균 연결 군집 (단일 연결의 사슬 문제를 막는다):
       두 묶음 사이 연결된 쌍의 비율이 LINK_RATIO_MIN(절반) 이상이고 합친 크기가 MAX_GROUP 이하일 때만
       합친다. 후보 가운데 (비율, 평균 글자쌍 Jaccard) 가 가장 높은 쌍부터, 같으면 앞 문장이 빠른 쌍부터.
    3. 가치 연결: 2단계 뒤에도 혼자 남은 강조·가치 문장은 value_link 로 이어진 문장이 가장 많은
       묶음에 붙는다 (같으면 연결 비율, 그다음 앞선 묶음). 잎 하나를 붙일 뿐이라 사슬이 생기지 않는다.
    """
    jmap = {j.sent_id: j for j in judgements}
    cand = [s for s in posting.sentences if s.sent_id in jmap and jmap[s.sent_id].cls == "unique"]
    n = len(cand)
    topic = [_emphasis_topic_text(c, jmap[c.sent_id]) for c in cand]
    link = [[False] * n for _ in range(n)]
    strength = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for k in range(i + 1, n):
            ta, tb = topic[i], topic[k]
            if similar(ta, jmap[cand[i].sent_id], tb, jmap[cand[k].sent_id]):
                link[i][k] = link[k][i] = True
            strength[i][k] = strength[k][i] = _strength(ta, tb)

    clusters: list[list[int]] = [[i] for i in range(n)]
    while True:
        best: tuple[float, float, int, int] | None = None
        pick: tuple[int, int] | None = None
        for x in range(len(clusters)):
            for y in range(x + 1, len(clusters)):
                cx, cy = clusters[x], clusters[y]
                if len(cx) + len(cy) > MAX_GROUP:
                    continue
                pairs = [(i, k) for i in cx for k in cy]
                linked = sum(1 for i, k in pairs if link[i][k])
                if not linked:
                    continue
                ratio = linked / len(pairs)
                if ratio < LINK_RATIO_MIN:
                    continue
                mean = sum(strength[i][k] for i, k in pairs) / len(pairs)
                key = (ratio, mean, -min(cx), -min(cy))
                if best is None or key > best:
                    best, pick = key, (x, y)
        if pick is None:
            break
        x, y = pick
        clusters[x] = sorted(clusters[x] + clusters[y])
        del clusters[y]

    # 3. 가치 연결: 혼자 남은 강조·가치 문장을 같은 일을 말하는 다른 섹션 묶음에 붙인다.
    for v in range(n):
        own = next(c for c in clusters if v in c)
        if len(own) != 1 or not _kinds(jmap[cand[v].sent_id]) & set(_VALUE_KINDS):
            continue
        best_c: list[int] | None = None
        best_key: tuple[int, float, int] | None = None
        for c in clusters:
            if c is own or len(c) >= MAX_GROUP:
                continue
            hits = sum(
                1 for o in c
                if value_link(cand[v], jmap[cand[v].sent_id], cand[o], jmap[cand[o].sent_id])
            )
            if not hits:
                continue
            key = (hits, hits / len(c), -min(c))
            if best_key is None or key > best_key:
                best_key, best_c = key, c
        if best_c is not None:
            best_c.append(v)
            best_c.sort()
            clusters.remove(own)

    clusters.sort(key=min)  # cand 는 공고 순서라 첫 문장 순서가 된다
    return [[cand[i].sent_id for i in sorted(c)] for c in clusters]


def build_signals(
    posting: Posting, judgements: list[SentenceJudgement], baseline: Baseline
) -> list[Signal]:
    jmap = {j.sent_id: j for j in judgements}
    smap = {s.sent_id: s for s in posting.sentences}
    order = {s.sent_id: n for n, s in enumerate(posting.sentences)}

    scored: list[tuple[int, int, list[str], dict[str, int]]] = []
    for ids in group_unique(posting, judgements):
        if not any(jmap[i].cls == "unique" for i in ids):  # V4 방어: 고유 문장이 1개 이상
            continue
        score, bd = score_group(posting, judgements, ids, baseline)
        if level_of(score) is None:
            continue
        scored.append((score, order[ids[0]], ids, bd))
    scored.sort(key=lambda x: (-x[0], x[1]))

    signals: list[Signal] = []
    used_names: set[str] = set()
    for n, (score, _, ids, bd) in enumerate(scored, start=1):
        top = max(
            ids,
            key=lambda i: (
                candidate_score(smap[i], jmap[i], baseline),
                "emphasis" in _kinds(jmap[i]),  # 같은 점수면 회사가 강조한 문장이 신호를 대표한다
                _NAME_SECTION_RANK.get(smap[i].section, 0),
                -order[i],
            ),
        )
        name = name_signal(smap[top], jmap[top])
        base, k = name, 2
        while name in used_names:
            suffix = f" ({k})"
            name = _truncate(base, NAME_MAX - len(suffix)) + suffix
            k += 1
        used_names.add(name)
        signals.append(
            Signal(
                signal_id=f"S{n}",
                name=name,
                sent_ids=ids,
                score=score,
                level=level_of(score),  # type: ignore[arg-type]
                breakdown=bd,
                named_by="engine",
            )
        )
        signals[-1].tier = signal_tier(signals[-1], posting)
    return signals
