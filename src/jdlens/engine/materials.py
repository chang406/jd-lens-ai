"""F4 내 자료: 연락처 가림 + 줄 번호 (메모리에서만 처리)."""
from __future__ import annotations

import re

from jdlens.models import MaterialLine, Materials

MAX_CHARS = 50_000
EMAIL_MASK = "[이메일]"
PHONE_MASK = "[전화번호]"

# 로컬 부분 64자, 도메인 라벨 63자 상한 (RFC 5321/1035). 상한이 없으면 '@' 없는 긴 영문 줄에서
# 시작 위치마다 줄 끝까지 훑어 시간이 제곱으로 는다.
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9\-]{1,63}(?:\.[A-Za-z0-9\-]{1,63}){1,10}")
_PFX = r"(?:\+82[\s\-.]?0?|0)"
_PHONE_RE = re.compile(
    r"(?<![\w+])(?:"
    + _PFX + r"1[016789][\s\-.]?\d{3,4}[\s\-.]?\d{4}"  # 휴대전화
    + r"|" + _PFX + r"(?:2|[3-6][1-5]|70|80)[\s\-.]\d{3,4}[\s\-.]\d{4}"  # 지역·인터넷 번호(구분자)
    + r"|0(?:2|[3-6][1-5]|70)\d{7,8}"  # 구분자 없는 유선
    + r")(?![\w])"
)


def mask_text(s: str) -> tuple[str, int]:
    s, n1 = _EMAIL_RE.subn(EMAIL_MASK, s)
    s, n2 = _PHONE_RE.subn(PHONE_MASK, s)
    return s, n1 + n2


def load_materials(text: str) -> Materials:
    text = text[:MAX_CHARS]
    lines: list[MaterialLine] = []
    masked = 0
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.strip()
        if not line:
            continue
        line, n = mask_text(line)
        masked += n
        lines.append(MaterialLine(line_id=len(lines) + 1, text=line))
    return Materials(lines=lines, masked_count=masked)


def join_materials(items: list[tuple[str, str]]) -> str:
    return "\n".join(f"[자료: {name}]\n{body.strip()}\n" for name, body in items).strip("\n")
