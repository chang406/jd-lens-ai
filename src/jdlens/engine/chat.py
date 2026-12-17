"""공고와 대화 (PRD F6): 질문 → 관련 문장 검색 → 근거 문장 ID가 붙은 짧은 답. 결정적, LLM 없음.

1. 근무·고용 조건 질문 (기간·원격·근무지·연봉·고용 형태·근무 시간)
   - 모든 섹션(기타 포함)에서 **물은 속성 자체**가 들어 있는 문장만 찾는다.
     예: "인턴 기간은?" → "3개월"처럼 기간 값이 있는 문장 우선, 없으면 '기간'이라는 말이 있는 문장.
   - 그런 문장이 없으면 found=False ("공고에서 … 정보를 찾지 못했어요").
2. 그 밖의 질문
   - 질문에서 의도 낱말(기술 스택·우대·업무·자격·회사 소개)과 질문 어미를 걷어 낸 질의 용어를 만들고,
     기준선 개념 동의어로 넓힌다 (쿠버네티스 ↔ Kubernetes·k8s).
   - 질의 용어가 있으면 **용어가 실제로 들어 있는 문장만** 근거가 된다 (관련 없는 문장을 "찾았어요"로 내지 않는다).
     점수 = BM25 + 글자쌍 겹침 보조 + 의도 섹션 가산, × 고유 문장 1.08. FOUND_MIN 미만이면 버린다.
   - 질의 용어가 없으면 의도 섹션 문장이 근거가 된다 ("우대 사항이 뭐야?").
   - 용어가 자격 요건에 있으면 "필수 요건이에요.", 우대 사항에만 있으면 "우대 사항이에요. 필수 요건은 아니에요."로
     결론부터 말하고, 그 결론의 근거 문장을 앞에 둔다.
답 (answer): 짧은 결론·틀 문장 + 근거가 있는 섹션 이름. 문장 본문은 넣지 않는다 (화면이 ID로 그린다).
"""
from __future__ import annotations

import math
import re

from jdlens.engine.baseline import has_hangul, load_baseline, normalize
from jdlens.engine.classify import content_tokens, strip_bullet
from jdlens.engine.signals import topic_units
from jdlens.models import SECTION_LABELS, ChatAnswer, Diagnosis, Gate, Posting, SentenceJudgement, Signal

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
ATTR_NOT_FOUND = "공고에서 {label} 정보를 찾지 못했어요. 공고에 없는 내용은 추측하지 않아요."
ATTR_FOUND = "공고에서 {label} 정보를 찾았어요. 근거 문장은 {where} 항목에 있어요. 아래 문장을 확인해 주세요."
REQUIRED_CONCLUSION = "필수 요건이에요. "
REQUIRED_PARTIAL_CONCLUSION = "자격 요건에 있어요. 다만 이 공고는 자격 요건 중 일부만 갖추면 된다고 적혀 있어요. "
PREFERRED_CONCLUSION = "우대 사항이에요. 필수 요건은 아니에요. "
DUTIES_CONCLUSION = "주요 업무에 나오는 내용이에요. "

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
    ("company", re.compile(r"회사 ?소개|팀 ?소개|어떤 ?팀|무슨 ?팀|어떤 ?회사|무슨 ?회사|조직|company|about", re.I),
     ("intro",), "회사·팀 소개와 관련된 내용을 찾았어요."),
    # "어떤 능력을 중요시하나요?", "어떤 사람을 원하나요?" — 낱말이 공고에 그대로 없어도 자격·우대·인재상 문장으로 간다
    ("value", re.compile(
        r"능력|역량|자질|스킬|skills?\b|인재상?|어떤 ?사람|어떤 ?분|어떤 ?개발자|중요(?:시|하게|한|해|하다)?|"
        r"가치|원하|찾는|강조|핵심|기대하|important|value|looking for", re.I),
     ("required", "preferred"), "공고가 중요하게 보는 점과 관련된 내용을 찾았어요."),
]
VALUE_CUE = re.compile(
    r"중요|핵심|가장|반드시|필수|원합니다|찾습니다|찾고|사람|분을|분이|분과|인재|역량|능력|강점|기대|"
    r"important|critical|key\b|must|looking for", re.I)
VALUE_CUE_BOOST = 1.2

# 질문 낱말 ↔ 공고에 흔히 쓰이는 다른 표현 (질의 용어를 넓힐 때만 쓴다)
_SYNONYMS: dict[str, tuple[str, ...]] = {
    "문제": ("과제", "이슈", "problem", "challenge"),
    "협업": ("커뮤니케이션", "소통", "협력", "collaborat"),
    "소통": ("커뮤니케이션", "협업", "communicat"),
    "경험": ("경력", "experience"),
    "경력": ("경험", "experience"),
    "성장": ("학습", "growth"),
    "주도": ("오너십", "owner", "자기주도", "주도적"),
    "오너십": ("owner", "주도", "책임"),
    "고객": ("사용자", "customer", "user"),
}

# 근거로 쓰지 않는 소제목 같은 줄: "[제품 문제 영역의 owner로서 일합니다]", "【팀 소개】"
_HEADING_LIKE = re.compile(r"^\s*(?:\[[^\]]{1,60}\]|【[^】]{1,60}】|<[^>]{1,60}>|「[^」]{1,60}」|#{1,6}\s.{1,60})\s*$")


def is_heading_like(text: str) -> bool:
    """줄 전체가 괄호로 감싼 짧은 제목이거나 '## 제목' 꼴이면 True (대화 근거에서 뺀다)."""
    return _HEADING_LIKE.match(text) is not None

# 근무·고용 속성: (이름, 질문 패턴, 강한 근거(값이 있음), 약한 근거(말만 있음))
_ATTRS: list[tuple[str, re.Pattern[str], re.Pattern[str], re.Pattern[str] | None]] = [
    ("기간", re.compile(r"기간|개월|몇 ?달|얼마 ?동안|duration|how long", re.I),
     re.compile(r"\d{1,3}\s{0,3}(?:개월|달|주|weeks?|months?)(?![가-힣]*\s?(?:이상의?\s?경력))", re.I),
     re.compile(r"기간|duration|period", re.I)),
    ("원격·재택 근무", re.compile(r"원격|재택|리모트|remote|wfh|work from home", re.I),
     re.compile(r"원격|재택|리모트|remote|wfh|work from home|하이브리드\s{0,3}근무|hybrid", re.I), None),
    ("연봉·급여", re.compile(r"연봉|급여|월급|보수|처우|페이|salary|compensation|\bpay\b", re.I),
     # '보수'는 "유지·보수"와 헷갈려 값으로 보지 않는다
     re.compile(r"연봉|급여|월급|처우|salary|compensation|\d\s{0,3}만\s{0,3}원|\$\s{0,3}\d", re.I), None),
    ("근무지", re.compile(r"근무지|근무 ?장소|근무 ?위치|어디서|어디에서|사무실|오피스|location|office", re.I),
     re.compile(r"근무지|근무\s{0,3}장소|근무\s{0,3}위치|소재지|오피스|사무실|location|office|"
                r"(?:서울|경기|판교|분당|부산|대전|대구|광주|인천|세종|제주|울산|수원)", re.I), None),
    ("고용 형태", re.compile(r"정규직|계약직|전환|근무 ?형태|고용 ?형태|채용 ?형태|full[- ]?time|contract|employment type", re.I),
     # 맨 '전환'은 "데이터를 자산으로 전환"처럼 흔한 말이라 고용 맥락의 전환만 본다
     re.compile(r"정규직|계약직|정직원|전환형|전환\s{0,3}(?:가능|검토|채용|기회|여부|조건)|파견|프리랜서|"
                r"full[- ]?time|part[- ]?time|contract(?:or)?\b|permanent", re.I), None),
    ("근무 시간", re.compile(r"근무 ?시간|출퇴근|유연 ?근무|몇 ?시|working hours", re.I),
     re.compile(r"근무\s{0,3}시간|출퇴근|유연\s{0,3}근무|시차\s{0,3}출근|\d{1,2}\s{0,2}시|\d{1,2}:\d{2}|working hours", re.I),
     None),
]
_PARTIAL_REQ = re.compile(r"(?:중|among)\s{0,3}\d\s{0,3}(?:개|가지)\s{0,3}이상|at least \d (?:of|from)", re.I)

# 질의 용어에서 뺄 질문 어미·일반 질문어
_QUESTION_NOISE = re.compile(
    r"(나요|인가요|가요|예요|이에요|에요|세요|줘요?|까요|할까|있어요|어때요|뭐야|뭔가요|무엇|어떤|어떻게|"
    r"알려|궁금|말해|설명|돼요?|되나|되요|해요?|야)$"
)
_QUESTION_WORDS = {
    "공고", "이", "그", "무엇", "뭐", "어디", "언제", "누가", "얼마", "어떤", "관련", "내용", "대해", "대한",
    "do", "does", "did", "you", "your", "is", "are", "was", "the", "a", "an", "what", "how", "any", "there",
    "we", "our", "they", "it", "this", "that", "can", "will", "should", "need", "needed", "per", "about",
    "사항", "항목", "정보", "부분", "쪽", "있", "없", "건가", "인지", "할까",
    # 질문의 주어·꾸밈말: 공고 문장에 그대로 나올 필요가 없다
    "팀", "회사", "저희", "여기", "이곳", "직무", "포지션", "가장", "제일", "주로", "특히", "많이", "보", "생각",
    "보는", "보나", "하는", "여기는", "생각하는", "것", "점",
}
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


def _term_groups(terms: list[str]) -> list[list[str]]:
    """질의 용어마다 동의어 묶음 (기준선 개념). 묶음 안 어느 말이 나와도 그 용어가 나온 것으로 본다."""
    try:
        bl = load_baseline()
    except Exception:  # noqa: BLE001 — 기준선이 없어도 대화는 돈다
        return [[t, *_SYNONYMS.get(t, ())] for t in terms]
    groups: list[list[str]] = []
    for t in terms:
        g = [t] + [v for v in _SYNONYMS.get(t, ()) if v != t]
        for c in bl.concepts_of_term(t):
            for v in bl.concept_terms(c):
                # 개념 묶음 안에서도 같은 대상의 다른 이름만 (2자 이상, 일반어 제외)
                if len(v) >= 2 and v not in g:
                    g.append(v)
        groups.append(g)
    return groups


def _group_tf(group: list[str], low: str) -> int:
    return sum(_tf(v, low) for v in group)


class _Scored:
    __slots__ = ("scores", "hits", "terms")

    def __init__(self) -> None:
        self.scores: dict[str, float] = {}
        self.hits: set[str] = set()
        self.terms: list[str] = []


def _score(question: str, posting: Posting, judgements: list[SentenceJudgement] | None) -> _Scored:
    out = _Scored()
    sents = posting.sentences
    if not sents:
        return out
    jmap = {j.sent_id: j for j in (judgements or [])}
    intents = _intents(question)
    boost_secs: set[str] = set()
    stack = False
    value = False
    for name, secs, _ in intents:
        boost_secs |= set(secs)
        stack = stack or name == "stack"
        value = value or name == "value"
    terms = _query_terms(question)
    out.terms = terms
    groups = _term_groups(terms)

    lows = [normalize(strip_bullet(s.text)) for s in sents]
    lens = [max(1, len(content_tokens(s.text))) for s in sents]
    avg = sum(lens) / len(lens)
    n = len(sents)
    q_units = topic_units(" ".join(terms)) if terms else set()

    idf: list[float] = []
    for g in groups:
        df = sum(1 for low in lows if _group_tf(g, low) > 0)
        idf.append(math.log(1 + (n - df + 0.5) / (df + 0.5)))

    for s, low, dl in zip(sents, lows, lens):
        if is_heading_like(s.text):
            continue  # 소제목은 근거가 아니다
        score = 0.0
        hit = False
        for g, w in zip(groups, idf):
            tf = _group_tf(g, low)
            if tf:
                hit = True
                score += w * tf * (K1 + 1) / (tf + K1 * (1 - B + B * dl / avg))
        if q_units and hit:
            su = topic_units(s.text)
            inter = len(q_units & su)
            if su and inter >= BIGRAM_MIN_SHARED:
                coeff = inter / min(len(q_units), len(su))
                if coeff >= BIGRAM_MIN_COEFF:
                    score += BIGRAM_WEIGHT * coeff
        if terms and not hit:
            continue  # 질의 용어가 하나도 없는 문장은 근거가 아니다
        if s.section in boost_secs and (not stack or s.section == "intro" or _has_latin_tech(s.text)):
            score += INTENT_BOOST
        if value and s.section != "etc" and VALUE_CUE.search(s.text):
            score += VALUE_CUE_BOOST
        j = jmap.get(s.sent_id)
        if j is not None and j.cls == "unique":
            score *= UNIQUE_MULT
        if score > 0:
            out.scores[s.sent_id] = score
            if hit:
                out.hits.add(s.sent_id)
    return out


def _ranked(
    question: str, posting: Posting, judgements: list[SentenceJudgement] | None
) -> list[tuple[str, float]]:
    order = {s.sent_id: i for i, s in enumerate(posting.sentences)}
    sc = _score(question, posting, judgements).scores
    return sorted(sc.items(), key=lambda kv: (-kv[1], order[kv[0]]))


def _attribute(question: str) -> tuple[str, re.Pattern[str], re.Pattern[str] | None] | None:
    for label, q, strong, weak in _ATTRS:
        if q.search(question):
            return label, strong, weak
    return None


def _attr_evidence(question: str, posting: Posting, attr: tuple[str, re.Pattern[str], re.Pattern[str] | None]) -> list[str]:
    """물은 속성이 들어 있는 문장 (값이 있는 문장 우선). 질의 용어가 더 많이 든 문장, 기타 섹션, 공고 순서로."""
    _, strong, weak = attr
    terms = [t for t in _query_terms(question) if not _attribute(t)]
    for rx in (strong, weak):
        if rx is None:
            continue
        cands = [s for s in posting.sentences if rx.search(strip_bullet(s.text)) and not is_heading_like(s.text)]
        if cands:
            order = {s.sent_id: i for i, s in enumerate(posting.sentences)}

            def key(s):  # noqa: ANN001, ANN202
                low = normalize(s.text)
                return (-sum(1 for t in terms if _tf(t, low)), s.section != "etc", order[s.sent_id])

            return [s.sent_id for s in sorted(cands, key=key)][:MAX_EVIDENCE]
    return []


def retrieve(
    question: str,
    posting: Posting,
    judgements: list[SentenceJudgement] | None,
    k: int = 4,
) -> list[str]:
    """관련 문장 ID를 점수 순으로 최대 k개 (근무·고용 속성 질문은 그 속성이 든 문장만)."""
    attr = _attribute(question)
    if attr is not None:
        return _attr_evidence(question, posting, attr)[: max(0, k)]
    return [sid for sid, sc in _ranked(question, posting, judgements) if sc >= FOUND_MIN][: max(0, k)]


def _where(ids: list[str], smap: dict[str, str]) -> str:
    secs: list[str] = []
    for sid in ids:
        label = SECTION_LABELS[smap[sid]]
        if label not in secs:
            secs.append(label)
    return ", ".join(f"'{s}'" for s in secs)


def answer(
    question: str, posting: Posting, judgements: list[SentenceJudgement] | None
) -> ChatAnswer:
    smap = {s.sent_id: s.section for s in posting.sentences}
    attr = _attribute(question)
    if attr is not None:
        ids = _attr_evidence(question, posting, attr)
        if not ids:
            return ChatAnswer(question=question, answer=ATTR_NOT_FOUND.format(label=attr[0]), sent_ids=[], found=False)
        text = ATTR_FOUND.format(label=attr[0], where=_where(ids, smap))
        return ChatAnswer(question=question, answer=text, sent_ids=ids, found=True)

    scored = _score(question, posting, judgements)
    order = {s.sent_id: i for i, s in enumerate(posting.sentences)}
    ranked = sorted(
        ((sid, sc) for sid, sc in scored.scores.items() if sc >= FOUND_MIN),
        key=lambda kv: (-kv[1], order[kv[0]]),
    )
    if not ranked:
        return ChatAnswer(question=question, answer=NOT_FOUND, sent_ids=[], found=False)
    best = ranked[0][1]
    ids = [sid for sid, sc in ranked if sc >= best * RELATIVE_MIN][:MAX_EVIDENCE]

    # 결론: 질문이 기술·용어를 짚었고 그 용어가 자격 요건/우대 사항에 있으면 먼저 말한다
    prefix = ""
    if scored.terms and scored.hits:
        req = [sid for sid, _ in ranked if sid in scored.hits and smap[sid] == "required"]
        pref = [sid for sid, _ in ranked if sid in scored.hits and smap[sid] == "preferred"]
        duty = [sid for sid, _ in ranked if sid in scored.hits and smap[sid] == "duties"]
        lead: list[str] = []
        if req:
            partial = any(_PARTIAL_REQ.search(s.text) for s in posting.sentences if s.section == "required")
            prefix = REQUIRED_PARTIAL_CONCLUSION if partial else REQUIRED_CONCLUSION
            lead = req[:1]
        elif pref:
            prefix = PREFERRED_CONCLUSION
            lead = pref[:1]
        elif duty and all(smap[i] in ("duties", "intro") for i in ids):
            prefix = DUTIES_CONCLUSION
        if lead:
            ids = (lead + [i for i in ids if i not in lead])[:MAX_EVIDENCE]

    intents = _intents(question)
    if scored.terms:
        frame = "질문과 관련된 내용을 공고에서 찾았어요."
    else:
        frame = intents[0][2] if intents else "질문과 가장 관련 있는 내용을 공고에서 찾았어요."
    text = f"{prefix}{frame} 근거 문장은 {_where(ids, smap)} 항목에 있어요. 아래 문장을 확인해 주세요."
    return ChatAnswer(question=question, answer=text, sent_ids=ids, found=True)


# ---------------------------------------------------------------- 시작 질문 (A57)
MAX_STARTERS = 3
_TIER_RANK = {"required": 0, "duties": 1, "preferred": 2, "intro": 3, "etc": 4}
_FALLBACK_STARTERS = ("근무 형태는 어떻게 되나요?", "이 공고는 어떤 사람을 원하나요?", "우대 사항은 뭐예요?", "주요 업무는 뭐예요?")


def starter_questions(
    posting: Posting,
    judgements: list[SentenceJudgement] | None,
    signals: list[Signal],
    diagnoses: list[Diagnosis],
    gates: list[Gate],
) -> list[str]:
    """대화창을 처음 열면 보일 질문. 걸림 조건 → 내 자료에 없거나 일부만 있는 신호 → 일반 질문 순서.

    이 엔진이 공고에서 답을 찾고, 그 근거가 걸림 조건·신호 자신의 문장을 가리키는 질문만 남긴다.
    같은 입력이면 같은 질문이다.
    """
    # (질문, 답의 근거가 이 문장 중 하나를 가리켜야 한다 — 없으면 None)
    cands: list[tuple[str, set[str] | None]] = [(f"{g.label} 조건, 꼭 맞춰야 하나요?", set(g.sent_ids)) for g in gates]
    verdict = {d.signal_id: d.verdict for d in diagnoses}
    # 내 자료가 없으면 진단이 없으니 신호 전부를 강도 순으로 본다
    weak = [s for s in signals if not diagnoses or verdict.get(s.signal_id) in ("missing", "partial")]
    weak.sort(key=lambda s: (verdict.get(s.signal_id) == "partial", s.level != "strong", _TIER_RANK.get(s.tier, 9), -s.score))
    cands.extend((f"{s.name}, 꼭 있어야 하나요?", set(s.sent_ids)) for s in weak)
    cands.extend((q, None) for q in _FALLBACK_STARTERS)
    out: list[str] = []
    seen_ids: set[tuple[str, ...]] = set()
    for q, must in cands:
        if len(out) >= MAX_STARTERS or q in out or len(q) > 80:
            continue
        ans = answer(q, posting, judgements)
        key = tuple(ans.sent_ids)
        if not ans.found or key in seen_ids:  # 같은 문장을 가리키는 질문은 하나만
            continue
        if must is not None and not must & set(ans.sent_ids):  # 낱말 조각만 겹친 엉뚱한 답은 버린다
            continue
        seen_ids.add(key)
        out.append(q)
    return out
