"""입력 칸에 들어온 글이 링크인지 글인지 가른다 (DECISION A41). 결정적, 네트워크 없음.

사용자는 공고 칸 하나에 공고 글을 붙여넣기도 하고, 주소만 넣기도 하고, 앱의 공유 버튼이 만든
"[회사] 직무 https://…" 같은 짧은 글을 넣기도 한다. 어느 쪽인지 묻지 않고 여기서 알아본다.
"""
from __future__ import annotations

import re

MAX_URL_CHARS = 2048
SHARE_TEXT_MAX = 150  # 링크를 뺀 나머지가 이보다 길면 공고 글로 본다 (본문에 링크가 섞인 것)

_URL_RE = re.compile(r"https?://[^\s<>\"'“”]{3,2048}", re.IGNORECASE)
# 스킴 없이 붙여넣은 주소 하나: "www.example.com/wd/123", "jobs.example.co.kr/1"
_BARE_RE = re.compile(r"^(?:[A-Za-z0-9-]{1,63}\.){1,5}[A-Za-z]{2,24}/\S{0,2000}$|^www\.(?:[A-Za-z0-9-]{1,63}\.){1,5}[A-Za-z]{2,24}$")
# 내 자료의 링크 줄. 앞에 "포트폴리오:" 같은 짧은 이름표가 있어도 된다 (붙여넣은 글에서만 이름표를 허용)
_LINK_LINE_RE = re.compile(r"^\s*<?(https?://[^\s<>]{4,2000})>?\s*$", re.IGNORECASE)
_LABELED_LINE_RE = re.compile(r"^\s*(?:[-*•·]\s{0,3})?[^\s:：/][^:：/\n]{0,19}[:：]\s{0,3}<?(https?://[^\s<>]{4,2000})>?\s*$", re.IGNORECASE)


def _trim_tail(url: str) -> str:
    """문장 끝에 붙은 마침표·닫는 괄호를 뗀다 (짝이 맞는 괄호는 주소의 일부로 둔다)."""
    while url and (url[-1] in ".,;!?…" or (url[-1] == ")" and url.count("(") < url.count(")"))):
        url = url[:-1]
    return url


def find_links(text: str) -> list[str]:
    out: list[str] = []
    for m in _URL_RE.finditer(text):
        u = _trim_tail(m.group(0))
        if u not in out:
            out.append(u)
    return out


def links_only(text: str) -> list[str]:
    """글이 사실상 링크뿐이면 그 링크들, 공고 글이면 빈 목록."""
    s = text.strip()
    if not s or len(s) > 4 * MAX_URL_CHARS:
        return []
    if _BARE_RE.match(s):
        return ["https://" + s]
    links = find_links(s)
    if not links:
        return []
    rest = _URL_RE.sub("", s).strip()
    return links if len(rest) <= SHARE_TEXT_MAX else []


def material_link(line: str, *, labeled: bool = False) -> str | None:
    """내 자료의 한 줄이 링크 줄이면 주소. labeled면 "포트폴리오: https://…"도 받는다."""
    m = _LINK_LINE_RE.match(line) or (_LABELED_LINE_RE.match(line) if labeled else None)
    return m.group(1) if m else None


# 본문을 스크립트로 따로 불러오는 채용 사이트: 같은 공고의 본문 주소로 바꿔 읽는다 (DECISION A59).
# 사이트 구조에 맞춘 규칙이지 특정 공고·회사에 맞춘 규칙이 아니다. 주소 모양이 다르면 그대로 둔다.
_SARAMIN_RE = re.compile(
    r"^https?://(?:www\.|m\.)?saramin\.co\.kr/zf_user/jobs/(?:relay/)?view\?(?:[^#]{0,1500}&)?rec_idx=(\d{1,12})(?:[&#]|$)",
    re.IGNORECASE,
)
SARAMIN_DETAIL = "https://www.saramin.co.kr/zf_user/jobs/relay/view-detail?rec_idx={rec_idx}"


def posting_body_url(url: str) -> str | None:
    """공고 링크의 본문이 다른 주소에 있으면 그 주소, 아니면 None."""
    m = _SARAMIN_RE.match(url.strip()[:2048])
    return SARAMIN_DETAIL.format(rec_idx=m.group(1)) if m else None
