"""증거 깊이 (F14, DECISION A55): 내 자료 줄마다 근거가 어떤 종류인지 본다. 결정적, LLM 없음.

깊이는 점수가 아니라 근거의 종류다. 합계·평균으로 요약하지 않는다.

    L5 실측 성과   만든 것 + 잰 숫자 ("820ms에서 310ms로 줄였다", "60% 절감")
    L4 사용자 검증 만든 것 + 남이 썼다는 표현 ("6명이 쓰는", "사용 중", "adopted")
    L3 독립 구현   만든 것 (교육 과정 밖, 또는 '개인 프로젝트·직접·처음부터'가 함께 있음)
    L2 교육 실습   만든 것 + 교육·학습 맥락 ("부트캠프 과제로 구현", "강의를 듣고 구축")
    L1 학습        만든 것 없이 배운 것 ("수강", "자격증 취득", "부트캠프 수료")
    없음           소제목·연락처, 자기소개 문장, 기술 나열("Python, Docker")

위에서부터 처음 맞는 것을 고른다. '만든 것'은 진단(F4)과 같은 행동 낱말로 본다.
단서 낱말은 `data/frameworks/gap_v1.yaml`에 있고, 걸린 단서는 그 줄의 글자 그대로 남긴다(왜 그렇게 봤는지 보이게).

한계: 한 줄만 본다. 프로젝트 이름 줄 아래 여러 줄로 나눠 적으면 아래 줄의 깊이가 낮게 나올 수 있다.
"""
from __future__ import annotations

import re
from collections.abc import Iterable

from jdlens.engine.baseline import has_hangul
from jdlens.engine.diagnose import action_words
from jdlens.engine.framework import Framework, load_framework
from jdlens.engine.materials import is_label_line
from jdlens.models import Depth, Diagnosis, LineDepth, Materials

MAX_LINE_CHARS = 600   # 이보다 긴 줄은 앞부분만 본다 (입력 상한, 정규식 시간)
MAX_CUES = 4           # 화면에 보일 단서 수
LISTING_MIN_ITEMS = 3
LISTING_ITEM_WORDS = 4

# 날짜·연도: 성과 숫자로 세지 않는다 ("2024", "2024.03", "24.03~24.06", "2025년 6월")
_DATE = re.compile(r"(?<!\d)(?:(?:19|20)\d{2}(?:\s?[.\-/년]\s?\d{1,2}(?:\s?[.\-/월]\s?\d{1,2})?)?|\d{2}\.\d{2}(?=\s?[~\-–]|$))")
# 전후 비교: "820ms에서 310ms", "3시간 → 50분", "from 9s to 2s"
_BEFORE_AFTER = re.compile(
    r"\d[\d.,]{0,10}\s?[A-Za-z가-힣%]{0,6}\s?(?:에서|→|->|=>)\s?(?:[A-Za-z가-힣]{1,6}\s)?\d[\d.,]{0,10}\s?[A-Za-z가-힣%]{0,4}"
    r"|from\s\S{0,12}?\d\S{0,8}\sto\s\S{0,12}?\d\S{0,8}",
    re.IGNORECASE,
)
# 숫자와 바로 뒤 단위. 영문·숫자에 붙은 숫자("p95", "v2")는 세지 않는다
_NUMBER = re.compile(r"(?<![A-Za-z\d.,])(\d[\d.,]{0,10})\s?([가-힣]{1,3}|[A-Za-z%]{1,6})?")
# 남이 썼다는 표현 가운데 낱말 목록으로 못 적는 것: "40명이 한 학기 동안 사용"
_COUNTED_USE = re.compile(r"\d{1,7}\s?(?:명|인|팀|곳)[이가]?\s(?:\S{1,12}\s){0,3}?(?:쓰|사용|이용)")
_NOT_METRIC = ("분기", "시간대", "분야", "건물", "원칙")  # 단위처럼 시작하지만 잰 값이 아닌 말
_SEPARATOR = re.compile(r"[,/·|]")


def _find(words: Iterable[str], low: str) -> str:
    """목록의 낱말 가운데 줄에 처음 나오는 것. 영문은 낱말 앞 경계를 본다."""
    for w in words:
        if has_hangul(w):
            if w in low:
                return w
        elif re.search(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z])", low):
            return w
    return ""


def _original(text: str, low_hit: str) -> str:
    """소문자로 찾은 단서를 줄의 글자 그대로 돌려준다."""
    i = text.lower().find(low_hit)
    return text[i : i + len(low_hit)] if i >= 0 else low_hit


def _metric(text: str, low: str, fw: Framework) -> str:
    """잰 숫자가 있으면 그 글자. 전후 비교이거나, 나아졌다는 말과 같은 줄에 있는, 잰 단위(%·배·ms·초 …)가 붙은 숫자."""
    plain = _DATE.sub(" ", text)
    m = _BEFORE_AFTER.search(plain)
    if m:
        return m.group(0).strip()
    if not _find(fw.depth.cues.improve, low):
        return ""
    units = tuple(fw.depth.cues.metric_units)
    for n in _NUMBER.finditer(plain):
        unit = (n.group(2) or "").lower()
        if unit.startswith(units) and not unit.startswith(_NOT_METRIC):
            return n.group(0).strip()
    return ""


def _is_listing(text: str) -> bool:
    parts = [p.strip() for p in _SEPARATOR.split(text) if p.strip()]
    return len(parts) >= LISTING_MIN_ITEMS and all(len(p.split()) <= LISTING_ITEM_WORDS for p in parts)


def line_depth(line_id: int, text: str, fw: Framework | None = None) -> LineDepth:
    fw = fw or load_framework()
    text = text[:MAX_LINE_CHARS]
    if is_label_line(text):
        return LineDepth(line_id=line_id)
    c = fw.depth.cues
    low = text.lower()
    for word in fw.depth.ignore:
        low = low.replace(word, " ")
    masked = low if low == text.lower() else _mask(text, fw.depth.ignore)

    build = action_words(masked)
    learn, edu = _find(c.learn, low), _find(c.edu, low)
    own = _find(c.own, low)
    users = _find(c.users, low)
    if not users:
        m = _COUNTED_USE.search(masked)
        users = m.group(0).lower() if m else ""
    cues: list[str] = []

    def note(kind: str, hit: str) -> None:
        tag = f"{kind}:{_original(text, hit) if kind != 'build' else hit}"
        if hit and tag not in cues:
            cues.append(tag)

    level: Depth | None
    if build:
        metric = _metric(masked, low, fw)
        if metric:
            level = 5
            note("metric", metric)
        elif users:
            level = 4
            note("users", users)
        elif own:
            level = 3
            note("own", own)
        elif edu or learn:
            level = 2
            note("edu", edu)
            note("learn", learn)
        else:
            level = 3
        for w in build:
            note("build", w)
    elif learn or edu:
        level = 1
        note("learn", learn)
        note("edu", edu)
    else:
        return LineDepth(line_id=line_id, listing=_is_listing(text))
    return LineDepth(line_id=line_id, level=level, cues=cues[:MAX_CUES])


def _mask(text: str, ignore: Iterable[str]) -> str:
    """ignore 낱말을 같은 길이의 빈칸으로 바꾼다 (글자 위치와 대소문자는 그대로)."""
    out = text
    for word in ignore:
        start = 0
        low = out.lower()
        while True:
            i = low.find(word, start)
            if i < 0:
                break
            out = out[:i] + " " * len(word) + out[i + len(word):]
            start = i + len(word)
    return out


def cue_words(ld: LineDepth) -> list[str]:
    """사람에게 보일 단서 글자 ('edu:부트캠프' → '부트캠프')."""
    return [c.split(":", 1)[1] for c in ld.cues if ":" in c]


def depth_note(ld: LineDepth | None, fw: Framework | None = None) -> str:
    """근거 줄 옆 이름표 한 줄. 예: "L2 교육 실습 · 단서: '부트캠프', '구현'". 판정 없음이면 빈칸."""
    if ld is None or ld.level is None:
        return ""
    fw = fw or load_framework()
    words = ", ".join(f"'{w}'" for w in cue_words(ld))
    return fw.depth_label(ld.level) + (f" · 단서: {words}" if words else "")


def depths(materials: Materials | None, fw: Framework | None = None) -> list[LineDepth]:
    """내 자료 모든 줄의 깊이 (줄 순서)."""
    if materials is None:
        return []
    fw = fw or load_framework()
    return [line_depth(ln.line_id, ln.text, fw) for ln in materials.lines]


def max_depth(line_ids: Iterable[int], line_depths: Iterable[LineDepth]) -> Depth | None:
    """근거 줄 가운데 가장 깊은 것. 근거가 없거나 모두 판정 없음이면 None."""
    by_id = {d.line_id: d.level for d in line_depths}
    levels = [by_id[i] for i in line_ids if by_id.get(i) is not None]
    return max(levels) if levels else None  # type: ignore[type-var,return-value]


def with_depth(diagnoses: list[Diagnosis], line_depths: list[LineDepth]) -> list[Diagnosis]:
    """진단마다 depth를 근거 줄로 다시 정한다. 엔진·AI·재검증 어느 경로에서 와도 같은 값이 된다."""
    return [d.model_copy(update={"depth": max_depth(d.line_ids, line_depths)}) for d in diagnoses]


__all__ = ["cue_words", "depth_note", "depths", "line_depth", "max_depth", "with_depth"]
