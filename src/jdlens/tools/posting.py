"""fetch_job_posting과 섹션 분리 (F1). LLM을 부르지 않는다."""
from __future__ import annotations

import re
from datetime import datetime, timezone

import httpx

from jdlens.models import Posting, SectionName, Sentence, ToolError
from jdlens.tools.web import FetchError, default_client, extract_main_text, fetch_html

MIN_POSTING_CHARS = 200
MAX_HEADING_CHARS = 30

# 공백을 없앤 소문자 제목에 포함되면 그 섹션으로 본다. 위에서부터 먼저 맞는 것을 쓴다.
_HEADING_PATTERNS: list[tuple[SectionName, tuple[str, ...]]] = [
    ("preferred", ("우대", "이런분이면더", "preferred", "nicetohave", "bonus")),
    ("required", ("자격요건", "필수", "지원자격", "이런분을찾", "requirements", "qualifications")),
    ("duties", ("주요업무", "담당업무", "업무내용", "하는일", "이런일을", "responsibilities",
                "whatyou'lldo", "whatyouwilldo")),
    ("etc", ("근무조건", "전형절차", "채용절차", "복지", "혜택", "기타", "근무지", "지원방법",
             "benefits", "hiringprocess")),
    ("intro", ("회사소개", "팀소개", "조직소개", "about", "우리팀", "어떤팀")),
]
_HEADING_DECORATION = re.compile(r"^[\s#\[\]■▶●◆<>【】]*(?:\d+[.)])?\s*|[\s\[\]<>【】:]*$")
_BULLET = re.compile(r"^\s*(?:[-•·*◦▪]|\d+[.)])\s+")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def detect_heading(line: str) -> SectionName | None:
    """줄이 섹션 제목이면 섹션 이름을, 아니면 None을 돌려준다."""
    if re.match(r"^\s*[-•·*◦▪]\s", line):
        return None
    title = _HEADING_DECORATION.sub("", line)
    if not title or len(title) > MAX_HEADING_CHARS:
        return None
    key = re.sub(r"\s+", "", title).lower()
    for section, patterns in _HEADING_PATTERNS:
        if any(pattern in key for pattern in patterns):
            return section
    return None


def split_sections(text: str) -> list[Sentence]:
    """공고 본문을 섹션별 문장으로 나눈다. 첫 제목 앞의 글은 회사·팀 소개로 본다."""
    section: SectionName = "intro"
    counts: dict[str, int] = {}
    sentences: list[Sentence] = []
    for line in text.splitlines():
        heading = detect_heading(line)
        if heading:
            section = heading
            continue
        for part in _SENTENCE_END.split(_BULLET.sub("", line).strip()):
            if len(part.strip()) < 2:
                continue
            counts[section] = counts.get(section, 0) + 1
            sentences.append(
                Sentence(sent_id=f"{section}-{counts[section]}", section=section, text=part.strip())
            )
    return sentences


def build_posting(text: str, url: str | None, fetched_at: datetime) -> Posting | ToolError:
    """가져온 본문 또는 붙여넣은 텍스트로 Posting을 만든다."""
    sentences = split_sections(text)
    if not sentences:
        return ToolError(error="공고 본문이 비어 있습니다")
    return Posting(url=url, fetched_at=fetched_at, text=text, sentences=sentences)


def fetch_job_posting(
    url: str, client: httpx.Client | None = None, now: datetime | None = None
) -> Posting | ToolError:
    try:
        html = fetch_html(url, client or default_client())
    except FetchError as exc:
        return ToolError(error=str(exc))
    except httpx.HTTPError as exc:
        return ToolError(error=f"연결에 실패했습니다: {type(exc).__name__}")
    text = extract_main_text(html)
    if len(text) < MIN_POSTING_CHARS:
        return ToolError(error="본문이 너무 짧습니다. 공고 텍스트를 직접 붙여넣어 주세요")
    return build_posting(text, url, now or datetime.now(timezone.utc))
