"""신호 (PRD F3): 고유 문장을 주제로 묶고, 코드 규칙(PRD §5.1)으로 강도를 계산한다.

묶기 (결정적, 단일 연결 군집)
- 대상: 판정이 unique 인 문장만. 그래서 신호의 근거 문장이 전부 공통일 수 없다 (V4).
- 두 문장을 같은 주제로 보는 경우 (하나라도 맞으면 연결):
    1. 주제 글자쌍(bigram) Jaccard ≥ 0.20
    2. 주제 글자쌍 겹침 계수(|A∩B| / min(|A|,|B|)) ≥ 0.40 이고 겹친 글자쌍이 3개 이상
       (짧은 우대 문장이 긴 업무 문장의 일부를 반복하는 경우를 잡는다)
    3. 같은 환경·제약 / 도메인 / 기준선 밖 기술 값을 공유 (예: 둘 다 tech:Kueue)
    4. 같은 산출물을 만드는 일(making 의 산출물 단어가 같음)이고 Jaccard ≥ 0.08
  주제 글자쌍: 문장을 낱말로 나눠 조사·어미와 일반어(경험·운영·개발 …)를 뺀 뒤, 낱말마다 글자쌍.
  영문 낱말은 통째로 하나의 원소. 섹션을 가리지 않고 묶는다 → 섹션 반복 가점의 근거.
- 연결 요소(union-find)가 한 신호다. 문장 순서는 공고 순서.

강도 (score_group, 조건마다 그룹당 한 번)
  emphasis +3  강조어          position +2  intro·duties 에 있음
  making   +2  산출물 제작     repeat   +2  2개 이상 섹션에 걸침
  specific +1  환경·제약·도메인·기준선 밖 기술   preferred_only +1  우대 사항에만 있음
  6점 이상 strong, 3~5 medium, 2 이하는 버린다.

ID: 점수 내림차순, 같으면 공고에서 먼저 나온 신호가 앞. S1, S2 …
이름: 그룹에서 candidate_score 가 가장 높은 문장(같으면 앞 문장)을 다듬어 30자 이내로.
      기준선 밖 기술·환경 값이 이름에 없으면 앞에 붙인다.
"""
from __future__ import annotations

import re

from jdlens.engine.baseline import Baseline, has_hangul, normalize
from jdlens.engine.classify import SPECIFIC_KINDS, ko_stem, strip_bullet, tag_kind, tag_value
from jdlens.models import Posting, Sentence, SentenceJudgement, Signal

STRONG_MIN = 6
MEDIUM_MIN = 3
NAME_MAX = 30

JACCARD_MIN = 0.20
OVERLAP_MIN = 0.40
OVERLAP_SHARED_MIN = 3
MAKING_JACCARD_MIN = 0.08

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
    """PRD §5.1 강도 규칙. 조건마다 그룹당 한 번만 센다."""
    jmap = {j.sent_id: j for j in judgements}
    smap = {s.sent_id: s for s in posting.sentences}
    sents = [smap[i] for i in sent_ids if i in smap]
    kinds: set[str] = set()
    for i in sent_ids:
        if i in jmap:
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

def topic_units(text: str) -> set[str]:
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
    ua, ub = topic_units(a_text), topic_units(b_text)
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

_NAME_TAILS = [
    r"\s*(?:하는\s*)?것을\s*(?:가장\s*)?중요하게\s*생각합니다",
    r"\s*[을를]?\s*가장\s*중요하게\s*생각합니다",
    r"\s*경험(?:이|을)?\s*(?:있으신|있는|보유하신|가지신|하신)\s*분",
    r"\s*(?:에\s*)?(?:능숙한|익숙한|가능하신|하신|있으신)\s*분",
    r"\s+분",
    r"\s*(?:해\s*)?본\s*경험",
    r"\s+본",
    r"\s*경험\s*우대",
    r"\s*우대(?:합니다)?",
    r"\s*경험",
    r"\s*(?:합니다|입니다|해요|합니다요)",
]
_EN_HEADS = [
    r"(?:strong\s+|solid\s+|deep\s+|proven\s+|hands-on\s+)?experience\s+(?:with|in|of|on)?\s*",
    r"(?:strong\s+)?(?:familiarity|proficiency|knowledge|understanding)\s+(?:with|of|in)\s+",
    r"ability\s+to\s+",
    r"you\s+will\s+",
]


def _clean_phrase(text: str) -> str:
    t = strip_bullet(text)
    t = re.sub(r"[.!?。]+$", "", t).strip()
    changed = True
    while changed:
        changed = False
        for pat in _NAME_TAILS:
            t2 = re.sub(pat + r"\s*$", "", t).strip()
            if t2 != t and len(t2) >= 4:
                t, changed = t2, True
    if not has_hangul(t):
        for pat in _EN_HEADS:
            t2 = re.sub(r"^" + pat, "", t, flags=re.IGNORECASE)
            if t2 != t and len(t2) >= 4:
                t = t2[:1].upper() + t2[1:]
                break
    return t.rstrip(" ,·-")


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    sp = cut.rfind(" ")
    if sp >= limit // 2:
        cut = cut[:sp]
    return cut.rstrip(" ,·-") + "…"


def name_signal(sentence: Sentence, judgement: SentenceJudgement) -> str:
    phrase = _clean_phrase(sentence.text) or sentence.text.strip()
    anchors: list[str] = []
    for t in judgement.specifics:
        if tag_kind(t) in ("tech", "context") and tag_value(t) not in anchors:
            anchors.append(tag_value(t))
    missing = [a for a in anchors[:2] if a.lower() not in phrase.lower()[:NAME_MAX]]
    if missing and has_hangul(phrase):
        prefix = "·".join(missing) + ": "
        if len(prefix) <= NAME_MAX // 2:
            return prefix + _truncate(phrase, NAME_MAX - len(prefix))
    return _truncate(phrase, NAME_MAX)


# ---------------- 묶기 ----------------

def group_unique(posting: Posting, judgements: list[SentenceJudgement]) -> list[list[str]]:
    """unique 문장을 주제로 묶는다. 각 그룹은 공고 순서, 그룹 목록은 첫 문장 순서."""
    jmap = {j.sent_id: j for j in judgements}
    cand = [s for s in posting.sentences if s.sent_id in jmap and jmap[s.sent_id].cls == "unique"]
    parent = list(range(len(cand)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i in range(len(cand)):
        for k in range(i + 1, len(cand)):
            if similar(cand[i].text, jmap[cand[i].sent_id], cand[k].text, jmap[cand[k].sent_id]):
                ri, rk = find(i), find(k)
                if ri != rk:
                    parent[max(ri, rk)] = min(ri, rk)
    groups: dict[int, list[str]] = {}
    for i, s in enumerate(cand):
        groups.setdefault(find(i), []).append(s.sent_id)
    return [groups[r] for r in sorted(groups)]


def build_signals(
    posting: Posting, judgements: list[SentenceJudgement], baseline: Baseline
) -> list[Signal]:
    jmap = {j.sent_id: j for j in judgements}
    smap = {s.sent_id: s for s in posting.sentences}
    order = {s.sent_id: n for n, s in enumerate(posting.sentences)}

    scored: list[tuple[int, int, list[str], dict[str, int]]] = []
    for ids in group_unique(posting, judgements):
        if not ids or all(jmap[i].cls == "common" for i in ids):  # V4 방어
            continue
        score, bd = score_group(posting, judgements, ids, baseline)
        if level_of(score) is None:
            continue
        scored.append((score, order[ids[0]], ids, bd))
    scored.sort(key=lambda x: (-x[0], x[1]))

    signals: list[Signal] = []
    used_names: set[str] = set()
    for n, (score, _, ids, bd) in enumerate(scored, start=1):
        top = max(ids, key=lambda i: (candidate_score(smap[i], jmap[i], baseline), -order[i]))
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
    return signals
