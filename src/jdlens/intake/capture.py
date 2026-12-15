"""공고 페이지 전체 복붙 정제 (DECISION A34·A35). 결정적, LLM·네트워크 없음.

사용자가 공고 페이지에서 Ctrl+A → Ctrl+C로 복사한 글에는 공고 본문 말고도 메뉴, 추천 공고,
푸터가 섞여 있다. 여기서는 **사이트를 가리지 않는 일반 규칙**만 쓴다 (특정 사이트 이름을 넣지 않는다).

0. `normalize_paste`: 폭 없는 공백·NBSP·탭 정리 (A37).
1. `mask_light`: 연락처와 "○○님을 위한/의/께/맞춤" 같은 호칭 앞 이름을 가린다 (가볍게, A35).
2. `number_lines`: 빈 줄을 빼고 1부터 줄 번호를 붙인다. 사이트 문구·반복 줄·추천 영역 표지를 표시한다.
3. `engine_bounds`: 규칙으로 본문 줄 범위를 정한다. AI가 없거나 실패하면 이 결과를 쓴다 (A3).
4. `apply_bounds`: 범위(포인터)를 검사하고 **원문 줄을 그대로** 잘라 본문·메타를 만든다 (A2).
   AI가 고른 범위도 같은 함수를 지난다. AI가 쓴 글은 본문으로 쓰지 않는다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from pydantic import BaseModel, Field

from jdlens.engine.materials import mask_text
from jdlens.intake.posting import _heading_of, is_site_chrome

MAX_CAPTURE_LINES = 3_000  # 입력 상한 (web 층의 글자 상한과 함께 처리량을 묶는다)
MIN_BODY_CHARS = 150  # 이보다 짧은 본문은 공고 본문을 못 찾은 것으로 본다
REPEAT_MAX_CHARS = 40  # 이 길이 이하의 줄이
REPEAT_MIN_COUNT = 3  # 이만큼 반복되면 화면 조각(메뉴·카드 머리)으로 표시한다
REPEAT_WINDOW = 6  # 이 줄 수 안에 반복 줄이 REPEAT_MIN_COUNT개 몰리면 카드 목록이 시작된 것으로 본다
NAME_MASK = "[이름]"

# 호칭 앞 이름: "김가명님을 위한", "Jane님의 추천", "홍길동 님 맞춤". 사이트가 로그인한 사람에게 붙이는
# 추천 문구만 노린다 ("고객님의 문제", "팀장님이"처럼 공고 본문에 흔한 말은 건드리지 않는다).
# 길이 제한으로 역추적을 막는다.
_NAME_RE = re.compile(
    r"(?<![가-힣A-Za-z])([가-힣]{2,5}|[A-Za-z][A-Za-z ]{0,18}[A-Za-z])\s?님"
    r"(?=\s{0,2}(?:을\s{0,2}위한|만을\s{0,2}위한|맞춤|께\s{0,2}(?:추천|딱)|의\s{0,2}(?:추천|맞춤|관심)|에게\s{0,2}(?:추천|딱)))"
)
# 본문이 끝나고 다른 공고·추천 묶음이 시작되는 줄 (짧은 줄만). 사이트 이름 없이 일반 표현만 쓴다.
_BREAK_RE = re.compile(
    r"추천\s{0,2}(?:포지션|공고|채용|직무)|(?:포지션|공고|채용)\s{0,2}추천|"
    r"(?:비슷한|유사한|관련|연관|다른)\s{0,2}(?:포지션|공고|채용|직무)|"
    r"이\s{0,2}(?:회사|기업)의\s{0,2}다른|함께\s{0,2}(?:본|보면|많이\s{0,2}본)|"
    r"같은\s{0,2}(?:업종|직무|직군|분야|회사|기업)의?\s{0,2}(?:포지션|공고|채용)|"
    r"님을\s{0,2}위한|맞춤\s{0,2}(?:포지션|공고)|"
    r"similar\s{1,2}(?:jobs|positions)|recommended\s{1,2}(?:jobs|for\s{1,2}you)|more\s{1,2}jobs|other\s{1,2}jobs",
    re.IGNORECASE,
)
_BREAK_MAX_CHARS = 40
_PROSE_MIN_CHARS = 20  # 첫 제목 바로 앞의 소개 문단으로 볼 최소 길이


_INVISIBLE_RE = re.compile("[\u200b\u200c\u200d\u2060\ufeff\u00ad]")
_SPACES_RE = re.compile("[\u00a0\u2002-\u200a\u202f\u205f\u3000]")


def normalize_paste(text: str) -> str:
    """복사한 글의 보이지 않는 문자를 정리한다 (A37).

    - 폭 없는 공백(U+200B 등)·BOM·소프트 하이픈은 지운다. 제목("주요\u200b업무")과 줄 비교가 어긋나지 않게.
    - NBSP 등 특수 공백은 보통 공백으로.
    - 탭은 줄바꿈으로: 표를 복사하면 칸이 탭으로 이어지는데, 칸마다 다른 내용(제목·값)이라 한 줄로 두면
      제목을 못 알아보고 문장이 섞인다.
    """
    text = _INVISIBLE_RE.sub("", text)
    text = _SPACES_RE.sub(" ", text)
    return text.replace("\t", "\n")


def mask_light(text: str) -> tuple[str, int]:
    """연락처(이메일·전화)와 호칭 앞 이름을 가린다. (가린 글, 가린 개수)."""
    text, n = mask_text(text)
    text, m = _NAME_RE.subn(NAME_MASK, text)
    return text, n + m


@dataclass(frozen=True)
class CaptureLine:
    no: int  # 1부터
    text: str
    chrome: bool = False  # 사이트 문구 (더보기·저작권 등)
    repeat: bool = False  # 짧은 줄이 여러 번 반복 (메뉴·카드 머리)
    breaker: bool = False  # 추천·다른 공고 묶음의 시작 표지
    heading: str | None = None  # 공고 섹션 제목이면 섹션 이름


def number_lines(text: str) -> list[CaptureLine]:
    raw = [ln.strip() for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    raw = [ln for ln in raw if ln][:MAX_CAPTURE_LINES]
    counts: dict[str, int] = {}
    for ln in raw:
        if len(ln) <= REPEAT_MAX_CHARS:
            counts[ln] = counts.get(ln, 0) + 1
    out: list[CaptureLine] = []
    for i, ln in enumerate(raw, start=1):
        h = _heading_of(ln)
        out.append(
            CaptureLine(
                no=i,
                text=ln,
                chrome=is_site_chrome(ln),
                repeat=counts.get(ln, 0) >= REPEAT_MIN_COUNT,
                breaker=len(ln) <= _BREAK_MAX_CHARS and _BREAK_RE.search(ln) is not None,
                heading=h[0] if h else None,
            )
        )
    return out


class LineRange(BaseModel):
    start: int = Field(description="첫 줄 번호 (1부터, 포함)")
    end: int = Field(description="끝 줄 번호 (포함)")


class Bounds(BaseModel):
    """붙여넣은 글의 어느 줄이 무엇인지 (줄 번호 포인터만)."""

    body: list[LineRange] = Field(default_factory=list, description="공고 본문 줄 범위")
    highlights: list[LineRange] = Field(default_factory=list, description="회사 실적·투자·수상 줄")
    tags: list[LineRange] = Field(default_factory=list, description="회사·공고 태그 줄")
    title_line: int | None = Field(default=None, description="공고 제목 줄")
    company_line: int | None = Field(default=None, description="회사 이름 줄")


@dataclass
class Capture:
    """정제 결과. 원문(붙여넣은 글 전체)은 들고 있지 않는다."""

    body: str
    body_lines: int
    dropped_lines: int
    title: str | None = None
    company: str | None = None
    highlights: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    masked: int = 0
    trimmed_by: str = "engine"  # engine | ai | none


def _section_headings(lines: list[CaptureLine]) -> list[int]:
    return [i for i, ln in enumerate(lines) if ln.heading is not None and not ln.chrome]


def engine_bounds(lines: list[CaptureLine]) -> Bounds:
    """규칙으로 본문 범위를 정한다.

    - 시작: 첫 섹션 제목. 그 바로 앞에 이어진 소개 문단(20자 이상, 반복·사이트 문구 아님)도 본문에 넣는다.
    - 끝: 시작 뒤 처음 나오는 추천 묶음 표지, 또는 6줄 안에 반복 줄이 3개 몰리는 곳의 바로 앞.
      거기까지 사이트 문구만 남는 꼬리는 뺀다.
    - 섹션 제목이 없으면 전체를 본문으로 둔다 (이미 본문만 붙여넣은 글).
    """
    if not lines:
        return Bounds()
    heads = _section_headings(lines)
    if not heads:
        return Bounds(body=[LineRange(start=1, end=lines[-1].no)])
    start = heads[0]
    while start > 0:
        prev = lines[start - 1]
        if prev.chrome or prev.repeat or prev.breaker or len(prev.text) < _PROSE_MIN_CHARS:
            break
        start -= 1
    end = len(lines) - 1
    for i in range(heads[0] + 1, len(lines)):
        if lines[i].breaker:
            end = i - 1
            break
        window = lines[i : i + REPEAT_WINDOW]
        if lines[i].repeat and sum(ln.repeat for ln in window) >= REPEAT_MIN_COUNT:
            end = i - 1  # 반복 줄이 몰린 곳(카드 목록)의 바로 앞
            break
    while end > start and (lines[end].chrome or lines[end].repeat):
        end -= 1
    return Bounds(body=[LineRange(start=lines[start].no, end=lines[end].no)])


def needs_trim(lines: list[CaptureLine], bounds: Bounds) -> bool:
    """AI 경계 찾기가 필요한가. 이미 깨끗한 글(규칙이 아무 줄도 안 빼고 표지도 없음)이면 False."""
    kept = sum(r.end - r.start + 1 for r in bounds.body)
    noisy = any(ln.repeat or ln.breaker for ln in lines)
    return noisy or kept < len(lines)


def _valid_ranges(ranges: list[LineRange], last: int) -> bool:
    spans = sorted((r.start, r.end) for r in ranges)
    for a, b in spans:
        if not (1 <= a <= b <= last):
            return False
    return all(spans[i][1] < spans[i + 1][0] for i in range(len(spans) - 1))


def _take(lines: list[CaptureLine], ranges: list[LineRange]) -> list[CaptureLine]:
    nos = {n for r in ranges for n in range(r.start, r.end + 1)}
    return [ln for ln in lines if ln.no in nos]


def _line(lines: list[CaptureLine], no: int | None) -> str | None:
    if no is None or not (1 <= no <= len(lines)):
        return None
    t = lines[no - 1].text
    return t if len(t) <= 100 else None


def merge_ranges(ranges: list[LineRange]) -> list[LineRange]:
    """겹치거나 맞닿은 범위를 합치고 순서대로 둔다 (같은 줄을 두 번 고른 것은 오류가 아니다)."""
    out: list[LineRange] = []
    for r in sorted(ranges, key=lambda r: (r.start, r.end)):
        if out and r.start <= out[-1].end + 1:
            out[-1] = LineRange(start=out[-1].start, end=max(out[-1].end, r.end))
        else:
            out.append(LineRange(start=r.start, end=r.end))
    return out


def tidy_bounds(lines: list[CaptureLine], bounds: Bounds) -> tuple[Bounds, list[str]]:
    """AI 범위 다듬기: 범위를 합치고, 실적·태그·제목·회사 줄이 틀리면 **그 항목만** 버린다.

    본문 범위는 여기서 고치지 않는다 (글 밖 범위는 `check_bounds`가 거른다). (다듬은 범위, 버린 항목 이름).
    """
    last = len(lines)
    dropped: list[str] = []
    fixed: dict[str, object] = {"body": merge_ranges(bounds.body)}
    for name, label in (("highlights", "실적"), ("tags", "태그")):
        group = merge_ranges(getattr(bounds, name))
        if _valid_ranges(group, last):
            fixed[name] = group
        else:
            fixed[name] = []
            dropped.append(label)
    for name, label in (("title_line", "제목 줄"), ("company_line", "회사 줄")):
        no = getattr(bounds, name)
        if no is not None and not (1 <= no <= last):
            dropped.append(label)
            no = None
        fixed[name] = no
    return Bounds(**fixed), dropped  # type: ignore[arg-type]


def check_bounds(lines: list[CaptureLine], bounds: Bounds) -> str | None:
    """범위가 쓸 만한지. 문제가 있으면 사유, 없으면 None."""
    last = len(lines)
    if not bounds.body:
        return "본문 범위가 없습니다"
    for group, label in ((bounds.body, "본문"), (bounds.highlights, "실적"), (bounds.tags, "태그")):
        if not _valid_ranges(group, last):
            return f"{label} 줄 범위가 맞지 않습니다"
    body = _take(lines, bounds.body)
    if sum(len(ln.text) for ln in body) < MIN_BODY_CHARS:
        return "본문이 너무 짧습니다"
    if not any(ln.heading for ln in body):
        return "본문에 주요 업무·자격 요건 같은 제목이 없습니다"
    return None


def apply_bounds(lines: list[CaptureLine], bounds: Bounds, *, masked: int = 0, by: str = "engine") -> Capture:
    """범위대로 원문 줄을 잘라낸다. 범위 검사는 `check_bounds`가 먼저 한다."""
    body = [ln for ln in _take(lines, bounds.body) if not ln.chrome]
    return Capture(
        body="\n".join(ln.text for ln in body),
        body_lines=len(body),
        dropped_lines=len(lines) - len(body),
        title=_line(lines, bounds.title_line),
        company=_line(lines, bounds.company_line),
        highlights=[ln.text for ln in _take(lines, bounds.highlights)][:20],
        tags=[ln.text for ln in _take(lines, bounds.tags)][:40],
        masked=masked,
        trimmed_by=by,
    )
