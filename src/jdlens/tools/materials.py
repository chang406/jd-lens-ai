"""load_my_materials (F4). 연락처를 가리고 줄 번호를 붙인다. 저장하지 않는다."""
from __future__ import annotations

import re

from jdlens.models import MaterialLine, ToolError

EMAIL_MASK = "[이메일 가림]"
PHONE_MASK = "[전화번호 가림]"

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_MOBILE = re.compile(r"(?<!\d)(?:\+82[-.\s]?)?0?1[016789][-.\s]?\d{3,4}[-.\s]?\d{4}(?!\d)")
_LANDLINE = re.compile(r"(?<!\d)0\d{1,2}[-.\s]\d{3,4}[-.\s]\d{4}(?!\d)")


def mask_contacts(text: str) -> str:
    text = _EMAIL.sub(EMAIL_MASK, text)
    text = _MOBILE.sub(PHONE_MASK, text)
    return _LANDLINE.sub(PHONE_MASK, text)


def load_my_materials(text: str) -> list[MaterialLine] | ToolError:
    """빈 줄을 빼고 1부터 줄 번호를 붙인다."""
    lines = [line.strip() for line in mask_contacts(text).splitlines() if line.strip()]
    if not lines:
        return ToolError(error="자료가 비어 있습니다")
    return [MaterialLine(line_id=i, text=line) for i, line in enumerate(lines, start=1)]
