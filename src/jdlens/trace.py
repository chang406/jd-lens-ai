"""단계별 추적 로그 (A58): AI 단계가 끝날 때마다 숫자만 한 줄 남긴다.

공고·내 자료·기사 글은 남기지 않는다. 값은 수와 짧은 이름(모델·단계)만 받고, 그 밖의 글은 버린다.
한 분석은 run 값으로 묶인다. 같은 공고를 설정만 바꿔 두 번 돌리면 줄끼리 비교할 수 있다.
"""
from __future__ import annotations

import logging
import re

log = logging.getLogger("jdlens.trace")

_NAME_RE = re.compile(r"[A-Za-z0-9_.\-]{1,40}")


def _value(v: object) -> str | None:
    if isinstance(v, bool):
        return "on" if v else "off"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return f"{v:.6f}".rstrip("0").rstrip(".") if v else "0"
    if isinstance(v, str) and _NAME_RE.fullmatch(v):
        return v
    return None  # 글은 남기지 않는다


def step(run: str, name: str, **values: object) -> str:
    """한 줄을 남기고 그 줄을 돌려준다 (테스트용)."""
    parts = [f"run={_value(run) or '-'}", f"step={_value(name) or '-'}"]
    for k, v in values.items():
        s = _value(v)
        if s is not None and _NAME_RE.fullmatch(k):
            parts.append(f"{k}={s}")
    line = " ".join(parts)
    log.info("trace %s", line)
    return line
