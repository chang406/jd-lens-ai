"""문장 판정 (PRD F2): 공고의 각 문장을 정보(info) / 공통(common) / 고유(unique)로 나눈다.

결정 규칙 (위에서부터 처음 맞는 것으로 정한다. LLM 없음, 같은 입력 → 같은 출력)

0. 근거 수집 — 문장마다 아래를 먼저 계산한다.
   - 공통 항목(matched_items): 기준선 common_items 키워드·정규식에 걸린 항목 이름.
   - 구체성 근거(specifics), 태그 형식 "종류:값":
       emphasis:가장   강조어 (가장·반드시·핵심·중요하게·must …)
       context:폐쇄망  회사 환경·제약 (폐쇄망·온프레미스·멀티 테넌트·고객사 상주·리전 …)
       domain:의료     특정 산업·도메인
       value:중요하게 생각  가치·일하는 방식 표현
       tech:Kueue      기준선에 없는 기술 이름 (영문 토큰 중 기준선 기술·일반 단어가 아닌 것.
                        한글 문장에서는 모든 영문 토큰, 영문 문장에서는 CamelCase·숫자 포함·
                        대문자 약어·문장 중간의 대문자 단어만 후보)
       making:도구+개발  산출물 단어와 제작 동사가 약 20자 안에 함께 있음
                        ("쉘 스크립트 작성"처럼 일반 역량 표현은 제외)
       metric:30%      수치 목표·규모 (연차 "3년 이상"은 제외 — 공통 항목 '경력 연차')
       focus:…         (보조) 소개·주요 업무에서 기준선이 설명하지 못하는 내용이 대부분인 문장
   - 정보 표시어(info_markers 범주), 요건 단서(requirement_cues, "~분"으로 끝남), 역할 단서.

1. 정보(info)
   a. 제목 줄 (짧고 ':'로 끝나거나 [ ]/#/■ 로 감싼 줄, 또는 짧은 줄에 제목 단어) → info
   b. etc 섹션: 요건 단서가 있고 복리후생·전형·조건·법적 표시어가 없을 때만 판정을 계속, 아니면 info
   c. intro 섹션: 섹션 자체가 info 쪽으로 기운다. 다음 중 하나여야 "역할을 설명하는 문장"으로 보고 계속한다.
        - 강조어나 가치 표현이 있음 (팀이 사람에게 바라는 것)
        - 요건 단서가 있음 ("~경험", "~분")
        - 산출물 제작(making) 근거가 있음
        - 팀·역할 단서(팀은, 포지션, you, team …)와 일 내용(공통 항목·기술명·업무 동사)이 함께 있음
      단, 정보 표시어(마케팅·복지 등)가 있고 강조·가치·요건 단서가 없으면 info (제작 근거로도 뒤집지 않음).
   d. duties/required/preferred: 복리후생·전형·조건·법적 표시어가 있고, 요건 단서·공통 항목·구체성 근거가
      모두 없을 때만 info. 내용 없는 아주 짧은 줄도 info.
2. 고유(unique): 핵심 구체성 근거(emphasis, context, domain, value, tech, making, metric, focus) 중 하나라도 있음.
   공통 키워드가 함께 있어도 고유다 (예: "Kueue 기반 큐잉으로 GPU 활용률을 높이는 스케줄링 설계").
3. 공통(common): 공통 항목에 걸리고 구체성 근거가 없음.
4. 나머지 (요건·업무인데 기준선이 전혀 설명하지 못함) → 고유, 근거 'baseline:없음'.

이유(reason)는 한 줄 한국어로, 어떤 규칙에 걸렸는지와 근거를 적는다.
"""
from __future__ import annotations

import re

from jdlens.engine.baseline import Baseline, has_hangul, normalize
from jdlens.models import Posting, Sentence, SentenceJudgement

# 핵심 구체성 근거 종류 (고유 판정에 쓰인다)
UNIQUE_KINDS = ("emphasis", "context", "domain", "value", "tech", "making", "metric", "focus")
# 강도 규칙 §5.1 '회사 환경·제약 또는 기준선에 없는 기술명'에 해당하는 종류
SPECIFIC_KINDS = ("context", "domain", "tech")

_HARD_INFO = ("benefits", "process", "conditions", "legal")
_INFO_LABEL = {
    "benefits": "복리후생",
    "process": "채용 절차",
    "conditions": "근무 조건",
    "legal": "법적 고지",
    "marketing": "회사 홍보",
    "culture": "회사 문화",
}

_BULLET = re.compile(r"^\s*(?:[-*•·▪▶►○●◦■□◆◇※✓✔]+|\d+[.)]|\(\d+\)|[a-zA-Z][.)]|[①-⑳])\s*")
_LATIN_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9+#.\-]*[A-Za-z0-9+#]|[A-Za-z]")
_METRIC = re.compile(
    r"(\d+(?:[.,]\d+)*)\s*(%|퍼센트|percent|배|x(?![a-z])|ms|밀리초|초 이내|초|분 이내|"
    r"tb|pb|gb|대|노드|nodes?|장|만\s*건|만|억|천|rps|qps|tps|req/s|times|gpus?)",
    re.IGNORECASE,
)
_YEARS = re.compile(r"\d+\s*\+?\s*(년|years?|yrs?)", re.IGNORECASE)
_PUNCT_END = re.compile(r"[\s.!?。…·:;,)\]]+$")

# focus(기준선 밖 내용) 계산에 쓰는 한글 일반어·어미
_KO_SUFFIXES = sorted(
    [
        "을", "를", "이", "가", "은", "는", "의", "에", "에서", "으로", "로", "와", "과", "도", "만",
        "하고", "하며", "하여", "해", "한", "할", "하는", "합니다", "입니다", "적", "적인", "적으로",
        "들", "에게", "까지", "부터", "이나", "나", "께서", "하게", "되는", "된", "될", "되어",
        "있는", "있게", "하기", "해서", "하면", "했던", "해본", "해 본",
    ],
    key=len,
    reverse=True,
)
_KO_FILLER = {
    "경험", "있으신", "있는", "분", "위한", "위해", "및", "등", "대한", "관련", "이해", "능력", "역량",
    "지식", "기반", "활용", "사용", "환경", "업무", "수행", "담당", "통해", "수", "것", "하는",
    "합니다", "등의", "또는", "이상", "가능한", "우대", "엔지니어", "개발자", "경우", "다양한",
    "여러", "새로운", "함께", "같은", "주요", "전반", "전반적인", "기술", "솔루션", "서비스",
    "시스템", "제품", "회사", "팀", "우리", "저희", "본", "있", "하", "되", "더", "잘", "좋은",
    "보유", "보유하신", "갖춘", "가진", "분을", "찾습니다", "모십니다", "필요", "필요한", "중",
    "내", "외", "통한", "직접", "실제", "다양", "개선", "운영", "개발", "구축", "관리", "설계",
    "만듭니다", "합니", "해본", "있습니다", "있도록", "하고", "있으면", "좋습니다",
    "팀은", "팀이", "팀의", "팀에", "팀과", "분이", "분을", "분은", "일을", "일이", "것을", "것이",
}


def strip_bullet(text: str) -> str:
    return _BULLET.sub("", text).strip()


def ko_stem(token: str) -> str:
    """한글 토큰의 조사·어미를 대충 떼어 낸다 (줄기 2자 이상 유지)."""
    t = token
    changed = True
    while changed:
        changed = False
        for suf in _KO_SUFFIXES:
            if t.endswith(suf) and len(t) - len(suf) >= 2:
                t = t[: -len(suf)]
                changed = True
                break
    return t


def content_tokens(text: str) -> list[str]:
    """의미 있는 낱말 (한글은 줄기, 영문은 소문자). 일반어는 뺀다."""
    t = normalize(strip_bullet(text))
    t = re.sub(r"[^\w\s+#/\-]", " ", t)
    out: list[str] = []
    for raw in t.split():
        tok = ko_stem(raw) if has_hangul(raw) else raw
        if not tok or tok in _KO_FILLER or len(tok) < 2 or tok.isdigit():
            continue
        out.append(tok)
    return out


# ---------------- 근거 계산 ----------------

def _is_heading(text: str, baseline: Baseline) -> bool:
    raw = text.strip()
    core = strip_bullet(raw)
    if not core or len(re.sub(r"\W", "", core)) < 2:
        return True
    if len(core) <= 30 and (
        core.endswith(":")
        or re.fullmatch(r"[\[【<〈《].*[\]】>〉》]", core)
        or raw.lstrip().startswith(("#", "■", "□", "◆", "◇"))
    ):
        return True
    squeezed = core.replace(" ", "")
    if len(core) <= 20 and (
        baseline.find("heading_words", core)
        or any(h.replace(" ", "") in normalize(squeezed) for h in baseline.heading_words if has_hangul(h))
    ):
        # "이런 분을 찾습니다" 같은 제목. 공통 항목이나 구체성이 없는 짧은 줄만.
        if not baseline.match_common(core) or core.endswith(("습니다", "합니다")) or len(core) <= 12:
            return True
    return False


def _ends_with_person(text: str) -> bool:
    t = _PUNCT_END.sub("", strip_bullet(text))
    return t.endswith("분") or t.endswith("분이면") or t.endswith("분을")


def _making(text_n: str, baseline: Baseline) -> list[str]:
    """산출물 + 제작 동사가 가까이 있으면 'making:산출물+동사'."""
    dels = baseline.matcher("deliverable_words").spans(text_n)
    if not dels:
        return []
    generic = baseline.matcher("generic_making_phrases").spans(text_n)
    verbs = baseline.matcher("making_words").spans(text_n)
    out: list[str] = []
    for ds, de, dk in dels:
        if any(gs <= ds and de <= ge for gs, ge, _ in generic):
            continue
        best: tuple[int, str] | None = None
        for vs, ve, vk in verbs:
            if vs < de and ds < ve:  # 겹치면 (예: "문서화") 제외
                continue
            dist = vs - de if vs >= de else ds - ve
            if dist <= 20 and (best is None or dist < best[0]):
                best = (dist, vk)
        if best is not None:
            tag = f"making:{dk}+{best[1]}"
            if tag not in out:
                out.append(tag)
    return out


def _unknown_tech(text: str, baseline: Baseline) -> list[str]:
    """기준선에 없는 기술 이름 후보 (원래 표기 그대로)."""
    core = strip_bullet(text)
    hangul = len(re.findall(r"[가-힣]", core))
    latin = len(re.findall(r"[A-Za-z]", core))
    english_mode = latin > hangul * 2
    covered = baseline.matcher("context_words").spans(normalize(core)) + baseline.matcher(
        "domain_words"
    ).spans(normalize(core))
    out: list[str] = []
    for i, m in enumerate(_LATIN_TOKEN.finditer(core)):
        tok = m.group(0).strip(".-")
        if len(tok) < 2 or re.fullmatch(r"v\d+(\.\d+)*", tok, re.IGNORECASE):
            continue
        if baseline.is_known_token(tok):
            continue
        parts = [p for p in re.split(r"[-/.]", tok) if p]
        if len(parts) > 1 and all(baseline.is_known_token(p) for p in parts):
            continue
        low = tok.lower()
        if any(low in normalize(core)[s:e] for s, e, _ in covered):
            continue
        if english_mode:
            camel = bool(re.search(r"[a-z][A-Z]", tok))
            digit = bool(re.search(r"\d", tok))
            acronym = tok.isupper() and len(tok) >= 2
            before = core[: m.start()].rstrip()
            sentence_start = i == 0 or before.endswith((".", ":", "!", "?", "(", "/", "—", "-"))
            capital_mid = tok[0].isupper() and not sentence_start
            if not (camel or digit or acronym or capital_mid):
                continue
        if tok not in out:
            out.append(tok)
    return out


def _metrics(text: str) -> list[str]:
    out: list[str] = []
    for m in _METRIC.finditer(text):
        span = m.group(0)
        if _YEARS.search(span):
            continue
        val = re.sub(r"\s+", "", span)
        if val not in out:
            out.append(val)
    return out


def _focus(text: str, baseline: Baseline) -> list[str]:
    """기준선 키워드로 설명되지 않는 낱말이 대부분이면 그 낱말 (최대 3개)."""
    if not has_hangul(text):
        return []
    toks = content_tokens(text)
    if len(toks) < 4:
        return []
    uncovered = [t for t in toks if not baseline.match_common(t) and not baseline.is_known_token(t)]
    if len(uncovered) >= 3 and len(uncovered) / len(toks) >= 0.65:
        return uncovered[:3]
    return []


def collect_specifics(sentence: Sentence, baseline: Baseline) -> list[str]:
    text = sentence.text
    tn = normalize(text)
    tags: list[str] = []
    tags += [f"emphasis:{w}" for w in baseline.find("emphasis_words", tn)]
    tags += [f"context:{w}" for w in baseline.find("context_words", tn)]
    tags += [f"domain:{w}" for w in baseline.find("domain_words", tn)]
    tags += [f"value:{w}" for w in baseline.find("value_words", tn)]
    tags += [f"tech:{w}" for w in _unknown_tech(text, baseline)]
    tags += _making(tn, baseline)
    tags += [f"metric:{v}" for v in _metrics(text)]
    return tags


def tag_kind(tag: str) -> str:
    return tag.split(":", 1)[0]


def tag_value(tag: str) -> str:
    return tag.split(":", 1)[1] if ":" in tag else tag


# ---------------- 판정 ----------------

def _fmt(tags: list[str], limit: int = 4) -> str:
    return ", ".join(tags[:limit]) + (" …" if len(tags) > limit else "")


_KIND_LABEL = {
    "emphasis": "강조",
    "context": "환경·제약",
    "domain": "도메인",
    "value": "가치",
    "tech": "기준선 밖 기술",
    "making": "산출물 제작",
    "metric": "수치",
    "focus": "기준선 밖 내용",
    "baseline": "기준선 없음",
}


def _describe(tags: list[str]) -> str:
    parts: list[str] = []
    for kind in UNIQUE_KINDS + ("baseline",):
        vals = [tag_value(t) for t in tags if tag_kind(t) == kind]
        if vals:
            parts.append(f"{_KIND_LABEL[kind]}({', '.join(vals[:3])})")
    return " · ".join(parts)


def judge_sentence(sentence: Sentence, baseline: Baseline) -> SentenceJudgement:
    text = sentence.text
    sec = sentence.section
    sid = sentence.sent_id

    def info(reason: str, items: list[str] | None = None) -> SentenceJudgement:
        return SentenceJudgement(sent_id=sid, cls="info", matched_items=items or [], reason=reason)

    if _is_heading(text, baseline):
        return info("정보: 제목 줄이거나 내용이 없는 줄")

    items = baseline.match_common(text)
    specifics = collect_specifics(sentence, baseline)
    info_cats = baseline.info_categories(text)
    hard_info = [c for c in _HARD_INFO if c in info_cats]
    req_cue = bool(baseline.find("requirement_cues", text)) or _ends_with_person(text)
    kinds = {tag_kind(t) for t in specifics}
    info_desc = ", ".join(f"{_INFO_LABEL.get(c, c)}({info_cats[c][0]})" for c in info_cats)

    # 1b. 기타 섹션
    if sec == "etc":
        if not (req_cue and not hard_info):
            why = f"정보: 기타 섹션" + (f", {info_desc}" if info_desc else ", 요건·업무 표현 없음")
            return info(why)

    # 1c. 소개 섹션
    if sec == "intro":
        wants = bool(kinds & {"emphasis", "value"})
        role = bool(baseline.find("role_markers", text))
        work = bool(items) or "tech" in kinds or bool(baseline.find("duty_verbs", text))
        role_desc = wants or req_cue or "making" in kinds or (role and work)
        if info_cats and not (wants or req_cue):
            return info(f"정보: 소개 섹션의 {info_desc}")
        if not role_desc:
            return info("정보: 회사·팀 소개 (역할이나 바라는 점을 말하지 않음)")

    # 1d. 업무·요건 섹션
    if sec in ("duties", "required", "preferred"):
        if hard_info and not req_cue and not items and not (kinds & set(UNIQUE_KINDS)):
            return info(f"정보: {info_desc}")
        if (
            not items
            and not specifics
            and not req_cue
            and not baseline.find("duty_verbs", text)
            and len(strip_bullet(text)) < 10
        ):
            return info("정보: 요건·업무 내용이 없는 짧은 줄")

    # 2. 고유: 구체성 근거
    if sec in ("intro", "duties") and not any(tag_kind(t) in UNIQUE_KINDS for t in specifics):
        specifics += [f"focus:{w}" for w in _focus(text, baseline)]
    core_tags = [t for t in specifics if tag_kind(t) in UNIQUE_KINDS]
    if core_tags:
        base = f" — 기준선 항목: {', '.join(items[:3])}" if items else ""
        return SentenceJudgement(
            sent_id=sid,
            cls="unique",
            matched_items=items,
            specifics=core_tags,
            reason=f"고유: {_describe(core_tags)}{base}",
        )

    # 3. 공통
    if items:
        return SentenceJudgement(
            sent_id=sid,
            cls="common",
            matched_items=items,
            specifics=[],
            reason=f"공통: 기준선 항목({', '.join(items[:4])})과 일치, 구체성 근거 없음",
        )

    # 4. 기준선이 설명하지 못하는 요건·업무
    return SentenceJudgement(
        sent_id=sid,
        cls="unique",
        matched_items=[],
        specifics=["baseline:없음"],
        reason="고유: 기준선 어느 항목에도 없는 요건·업무",
    )


def classify(posting: Posting, baseline: Baseline) -> list[SentenceJudgement]:
    """공고의 모든 문장을 문장 순서대로 판정한다."""
    return [judge_sentence(s, baseline) for s in posting.sentences]
