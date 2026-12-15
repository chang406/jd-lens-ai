"""F1 공고 입력: 텍스트 → 섹션·문장 (결정적, LLM 없음).

설계 선택
- 불릿 줄(`-`, `*`, `•`, `●`, `·`, `○`, `▪`, `■`가 아닌 목록 기호, `1.`, `1)`)은 한 문장이다.
  **불릿 기호와 그 뒤 공백만 제거**하고 나머지 글자는 원문 그대로 둔다
  (번호 `1.`/`1)`도 기호로 보고 제거한다).
- 불릿이 아닌 줄은 문장 끝(`다.`, `요.`, `. `, `!`, `?`)에서 나눈다. 마침표 뒤에 공백/줄 끝이
  없으면(3.5, v1.2.3, URL) 나누지 않는다. 마침표는 문장에 남긴다.
- 제목줄: `[주요 업무]`, `## What you'll do`, `■ 자격요건`, `1. 이런 일을 합니다` 처럼 꾸밈을 벗긴 뒤
  알려진 제목 표현과 정확히 같을 때만 제목이다 (불릿 줄은 제목이 아니다).
- 파일 맨 위의 `# key: value` 메타 줄은 무시하고 `# title:`만 제목으로 쓴다.
"""
from __future__ import annotations

import re

from jdlens.models import Posting, Sentence

# 제목 표현 (공백·기호 제거, 소문자 기준 정규화 후 비교)
_HEADINGS: dict[str, tuple[str, ...]] = {
    "duties": (
        "주요업무", "담당업무", "하는일", "업무내용", "주요역할", "담당역할", "이런일을합니다", "직무내용", "직무소개",
        "이런일을하게됩니다", "업무", "responsibilities", "keyresponsibilities", "whatyoulldo",
        "whatyouwilldo", "whatyoullbedoing", "yourrole", "therole", "duties", "roleandresponsibilities",
        "jobdescription", "whatwewillworkon",
    ),
    "required": (
        "자격요건", "필수요건", "필수자격", "지원자격", "필수사항", "자격조건", "이런분을찾습니다",
        "이런분을찾고있어요", "이런분이필요해요", "이런분과함께하고싶어요", "필수", "자격요건및우대사항", "requirements", "qualifications", "basicqualifications",
        "minimumqualifications", "requiredqualifications", "whatyoullneed", "whatwearelookingfor",
        "whoyouare", "musthaves", "required",
    ),
    "preferred": (
        "우대사항", "우대요건", "우대조건", "우대자격", "우대", "이런분이면더좋아요", "이런분이면더좋습니다",
        "이런분이면더좋아요", "이런분이라면더좋아요", "nicetohave", "nicetohaves", "preferred",
        "preferredqualifications", "bonuspoints", "bonus", "pluses", "plus", "whatwouldbeagreatplus",
    ),
    "intro": (
        "회사소개", "팀소개", "기업소개", "서비스소개", "소개", "포지션소개", "aboutus", "abouttheteam",
        "aboutthecompany", "aboutthejob", "abouttherole", "whoweare", "company", "overview", "team",
    ),
    "etc": (
        "혜택및복지", "혜택", "복지", "복리후생", "채용절차", "전형절차", "채용프로세스", "전형과정",
        "근무조건", "고용조건", "근무환경", "근무형태", "근무지", "기타", "지원방법", "유의사항",
        "benefits", "perks", "benefitsandperks", "hiringprocess", "interviewprocess", "howtoapply",
        "workconditions", "location", "compensation", "others", "etc", "notes",
        # 채용 사이트 화면의 정보 칸 제목 (A20): 이 아래 값(마감일, 주소, 태그)은 자격 요건이 아니다
        "근무지역", "근무위치", "마감일", "채용기간", "접수기간", "기술스택", "기술스택•툴", "기술스택툴", "태그",
    ),
}
_HEADING_TO_SECTION: dict[str, str] = {k: sec for sec, keys in _HEADINGS.items() for k in keys}

# 페이지 제목처럼 쓰이는 제목: 줄 자체는 버리고 intro로 둔다
_PAGE_TITLES = {"포지션상세", "채용상세", "채용공고", "공고상세", "jobdetails", "jobdescription"}
_PAGE_TITLES.discard("jobdescription")

# 채용 사이트 화면 문구 (버튼·안내·저작권). 공고 문장이 아니므로 버린다 (A20).
_CHROME_EXACT = {
    "상세정보더보기", "더보기", "접기", "팔로우", "탐색하기", "공유하기", "지원하기", "북마크", "저장하기",
    "목록으로", "목록보기", "신고하기", "관심기업", "즉시지원", "팔로잉", "전체보기",
}
_CHROME_RE = re.compile(
    r"무단\s{0,3}전재|재배포|크롤링할\s{0,3}수\s{0,3}없|저작권자|저작자산|영업자산|채용\s{0,3}정보는.{0,40}(?:동의|바탕)|"
    r"더\s{0,3}많은\s{0,3}포지션|지원할\s{0,3}만한|어떠한\s{0,3}보장도|copyright|all rights reserved|[©ⓒ]",
    re.IGNORECASE,
)


def is_site_chrome(line: str) -> bool:
    s = line.strip()
    if re.sub(r"[\s_/&·,.•]+", "", s).lower() in _CHROME_EXACT:
        return True
    return len(s) <= 200 and _CHROME_RE.search(s) is not None


_META_RE = re.compile(r"^#\s*([A-Za-z_][\w\- ]{0,30}):\s*(.*)$")
_BULLET_RE = re.compile(r"^\s*(?:[-*•●·○▪▫◦‣∙]|\d{1,2}[.)])\s+")
_DECOR_RE = re.compile(r"^[\s#■□◆◇▶▷▸►◎※★☆▣●○•\-–—*\[\(【<「『]+|[\s\]\)】>」』:：\-–—*]+$")
_NUM_PREFIX_RE = re.compile(r"^\s*\d{1,2}\s*[.)]\s*")
_ABBREV = {"e.g", "i.e", "etc", "vs", "inc", "co", "ltd", "mr", "ms", "dr", "approx"}
_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
# 문장 하나의 최대 길이. 이보다 긴 줄(줄바꿈 없는 붙여넣기, 공격성 입력)은 글자를 버리지 않고
# 이 길이 이하 조각으로 나눈다: 뒤 단계(분류·신호)의 문장 단위 처리 비용을 묶어 둔다.
MAX_SENTENCE_CHARS = 1_000


def _norm_heading(line: str) -> str:
    s = line.strip()
    s = _NUM_PREFIX_RE.sub("", s)
    s = _DECOR_RE.sub("", s)
    s = _DECOR_RE.sub("", s)
    s = s.replace("’", "").replace("'", "")
    return re.sub(r"[\s_/&·,]+", "", s).lower()


def _heading_of(line: str) -> tuple[str, str] | None:
    """제목이면 (section, 정규화키) 아니면 None."""
    s = line.strip()
    if not s or len(s) > 40:
        return None
    if _BULLET_RE.match(s) and not re.match(r"^\d{1,2}[.)]\s+\S", s):
        return None
    if re.match(r"^\d{1,2}[.)]\s+\S", s):
        # 번호 제목 ("1. 이런 일을 합니다")만 허용
        key = _norm_heading(s)
    else:
        if re.match(r"^[-*•●·○▪▫◦‣∙]\s", s):
            return None
        key = _norm_heading(s)
    if key in _PAGE_TITLES:
        return ("intro", key)
    sec = _HEADING_TO_SECTION.get(key) or _friendly_heading(key)
    return (sec, key) if sec else None


# 말투형 제목 (A37): "이런 업무를 하시게 돼요!", "이런 경험을 가지신 분을 찾고 있어요!", "이런 경험이 있다면 더욱 좋아요!",
# "우리 팀을 소개해요". 정확히 같은 표현 목록만으로는 사이트·회사마다 다른 말투를 못 따라가서, 짧은 줄이
# "이런 …"으로 시작할 때만 핵심 단어로 섹션을 고른다 (정규화된 키: 공백·기호 없음, 40자 이하).
_FRIENDLY_PREFERRED = re.compile(r"더욱?좋|우대|있다면|있으면|플러스|금상첨화")
_FRIENDLY_REQUIRED = re.compile(r"분|사람|동료|경험을가지|역량")
_FRIENDLY_DUTIES = re.compile(r"업무|일을|일이|문제를|역할|하시게|하게될|합류하시면")
_FRIENDLY_INTRO = re.compile(r"^(?:우리|저희)(?:팀|회사|조직)?(?:을|를)?소개|^(?:우리|저희)는이런")


def _friendly_heading(key: str) -> str | None:
    if len(key) > 25:
        return None
    if _FRIENDLY_INTRO.search(key):
        return "intro"
    m = re.match(r"^(?:함께)?이런(.+)$", key)
    if not m:
        return None
    rest = m.group(1)
    if _FRIENDLY_PREFERRED.search(rest):
        return "preferred"
    if _FRIENDLY_DUTIES.search(rest):
        return "duties"
    if _FRIENDLY_REQUIRED.search(rest):
        return "required"
    return None


def _split_sentences(line: str) -> list[str]:
    parts = _SPLIT_RE.split(line)
    out: list[str] = []
    for p in parts:
        if out:
            prev = out[-1]
            last_tok = prev.rsplit(None, 1)[-1].rstrip(".").lower()
            if prev.endswith(".") and (last_tok.isdigit() or last_tok in _ABBREV):
                out[-1] = f"{prev} {p}"
                continue
        out.append(p)
    return out


def _chunk(text: str, limit: int = MAX_SENTENCE_CHARS) -> list[str]:
    """limit자를 넘는 문장을 공백 자리에서(없으면 limit자에서) 잘라 조각으로 나눈다. 글자는 버리지 않는다."""
    out: list[str] = []
    while len(text) > limit:
        cut = -1
        for i in range(limit, limit // 2, -1):  # 뒤쪽 절반 안의 마지막 공백
            if text[i].isspace():
                cut = i
                break
        if cut == -1:
            cut = limit
        out.append(text[:cut])
        text = text[cut:].lstrip()
    out.append(text)
    return out


def parse_posting(text: str, source_url: str | None = None, title: str | None = None) -> Posting:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    meta_title: str | None = None
    i = 0
    # 파일 맨 위 메타 블록
    while i < len(lines):
        raw = lines[i].strip()
        if not raw:
            i += 1
            continue
        m = _META_RE.match(raw)
        if m:
            if m.group(1).lower() == "title" and m.group(2).strip():
                meta_title = m.group(2).strip()
            i += 1
            continue
        break
    body = lines[i:]

    section = "intro"
    counters: dict[str, int] = {}
    sentences: list[Sentence] = []

    def add(t: str) -> None:
        for piece in _chunk(t.strip()):
            piece = piece.strip()
            if len(piece) < 2:
                continue
            counters[section] = counters.get(section, 0) + 1
            sentences.append(Sentence(sent_id=f"{section}-{counters[section]}", section=section, text=piece))  # type: ignore[arg-type]

    for raw in body:
        line = raw.strip()
        if len(line) < 2 or is_site_chrome(line):
            continue
        h = _heading_of(line)
        if h:
            section = h[0]
            continue
        m = _BULLET_RE.match(line)
        if m:
            add(line[m.end():])
        else:
            for s in _split_sentences(line):
                add(s)

    return Posting(source_url=source_url, title=title or meta_title, sentences=sentences)
