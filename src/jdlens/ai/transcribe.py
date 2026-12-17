"""이미지로 된 PDF의 글자를 AI가 옮겨 적는다 (DECISION A44). AI 모드에서만 쓴다.

- 글자를 꺼낼 수 있는 PDF에는 쓰지 않는다. 코드가 읽은 글이 늘 먼저다.
- 쪽을 세로로 짧게 잘라 조각마다 따로 읽는다: 한 장을 통째로 보내면 줄어들어 작은 글자를 잘못 읽는다.
- 옮긴 글은 원본 이미지와 코드로 맞춰 볼 수 없다. 그래서 결과에 "AI가 읽음"을 꼭 표시한다.
- 실패한 조각은 빼고 나머지를 쓰며, 하나도 못 읽으면 FileReadError.
"""
from __future__ import annotations

import difflib
import io
import math
import re
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from jdlens.ai import prompts
from jdlens.ai.provider import BudgetExceeded
from jdlens.intake.files import FileReadError, FileText, clean_chars
from jdlens.models import Usage

TASK = "transcribe_pdf"
MAX_SLICES = 30  # 요청 하나가 쓰는 조각(=AI 호출) 상한
SLICE_RATIO = 0.6  # 조각 높이 / 폭. 2160px 폭의 화면 캡처에서 작은 본문 글자까지 읽힌 값
OVERLAP_RATIO = 0.02  # 잘린 줄이 사라지지 않게 아래로 조금 겹친다 (겹친 줄은 _join이 뺀다)
WORKERS = 4
MAX_TOKENS = 4000
UNREADABLE = "이미지로 된 PDF라 AI로 읽어 봤지만 글자를 찾지 못했어요. 내용을 글로 붙여넣어 주세요."
BUSY = "이미지로 된 PDF를 지금은 읽지 못해요. 잠시 뒤 다시 시도하거나 내용을 글로 붙여넣어 주세요."


class PageText(BaseModel):
    lines: list[str] = Field(default_factory=list, description="보이는 글자를 읽는 순서대로, 한 문장·항목을 한 줄로")


def _plan(reader: Any) -> tuple[list[tuple[int, float, float]], int]:
    """[(쪽 번호, 위쪽 비율, 아래쪽 비율)], 전체 쪽 수. 회전된 쪽은 자르지 않는다."""
    out: list[tuple[int, float, float]] = []
    pages = len(reader.pages)
    for i in range(min(pages, MAX_SLICES)):
        page = reader.pages[i]
        w, h = float(page.cropbox.width), float(page.cropbox.height)
        n = 1
        if w > 0 and h > 0 and not (page.rotation or 0) % 360:
            n = min(MAX_SLICES, max(1, math.ceil(h / (w * SLICE_RATIO) - 0.05)))
        for k in range(n):
            out.append((i, k / n, (k + 1) / n))
    return out, pages


def _slice(reader: Any, index: int, top: float, bottom: float) -> bytes:
    import pypdf
    from pypdf.generic import RectangleObject

    writer = pypdf.PdfWriter()
    page = writer.add_page(reader.pages[index])
    if (top, bottom) != (0.0, 1.0):
        b = page.cropbox
        left, right, up, h = float(b.left), float(b.right), float(b.top), float(b.height)
        low = max(float(b.bottom), up - bottom * h - (right - left) * OVERLAP_RATIO)
        box = RectangleObject((left, low, right, up - top * h))
        page.mediabox = box
        page.cropbox = box
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _key(line: str) -> str:
    return re.sub(r"\s+", "", line)


def _alike(a: str, b: str) -> bool:
    """겹친 자리의 같은 줄을 두 번 읽으며 한두 글자가 다르게 나온 경우."""
    return min(len(a), len(b)) >= 12 and difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.9


def _join(chunks: list[list[str]]) -> str:
    """조각을 잇는다. 겹친 자리에서 두 번 읽힌 줄은 한 번만, 잘려 읽힌 줄은 온전한 쪽을 남긴다."""
    out: list[str] = []
    for chunk in chunks:
        lines = [ln for ln in chunk if ln]
        while out and lines:
            prev, first = _key(out[-1]), _key(lines[0])
            if first and (first in prev or _alike(first, prev)):
                if len(first) > len(prev):  # 앞 조각에서 잘려 읽힌 줄: 온전한 쪽을 남긴다
                    out[-1] = lines[0]
                lines.pop(0)
            elif len(prev) >= 4 and (first.startswith(prev) or _alike(prev, first[:len(prev)])):
                out.pop()
                break
            else:
                break
        out.extend(lines)
    return "\n".join(out)


def transcribe_pdf(data: bytes, make: Callable[[int], Any], max_chars: int) -> tuple[FileText, Usage]:
    """(읽은 글, 사용량). make(조각 수): 조각마다 새 공급자를 만든다 (비용 계산기가 스레드마다 따로다)."""
    import pypdf

    usage = Usage()
    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            reader.decrypt("")
        plan, pages = _plan(reader)
    except Exception as e:  # noqa: BLE001 — 깨진 PDF
        raise FileReadError(UNREADABLE) from e
    todo = plan[:MAX_SLICES]
    lock = threading.Lock()  # pypdf 리더는 스레드 안전하지 않다. 조각은 쓸 때 만들어 메모리를 아낀다

    def read(job: tuple[int, float, float]) -> tuple[list[str] | None, Usage | None, bool]:
        provider = None
        try:
            with lock:
                part = _slice(reader, *job)
            provider = make(len(todo))
            raw = provider.complete_json(
                task=TASK, system=prompts.SYSTEM_PROMPTS[TASK], user="이 문서 조각의 글자를 모두 옮겨 적어 주세요.",
                schema=PageText.model_json_schema(), max_tokens=MAX_TOKENS, pdf=part)
            lines = PageText.model_validate(raw).lines
            return [ln.strip() for x in lines for ln in clean_chars(x).split("\n")], provider.usage, False
        except BudgetExceeded:
            return None, getattr(provider, "usage", None), True
        except (ValidationError, Exception):  # noqa: BLE001 — 조각 하나의 실패로 전체를 버리지 않는다
            return None, getattr(provider, "usage", None), False

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        results = list(pool.map(read, todo))
    for _, u, _ in results:
        if u is not None:
            usage.llm_calls += u.llm_calls
            usage.input_tokens += u.input_tokens
            usage.output_tokens += u.output_tokens
            usage.cache_read_tokens += u.cache_read_tokens
            usage.cache_write_tokens += u.cache_write_tokens
            usage.cost_usd += u.cost_usd
    good = [lines for lines, _, _ in results if lines is not None]
    if not good:
        raise FileReadError(BUSY, 503)
    text = _join(good)
    if len(_key(text.replace("[?]", ""))) < 10:
        raise FileReadError(UNREADABLE)
    notes: list[str] = []
    read_pages = todo[-1][0] + (1 if len(todo) == len(plan) or plan[len(todo)][0] != todo[-1][0] else 0)
    if read_pages < pages:
        notes.append(f"{pages}쪽 중 앞쪽 {max(1, read_pages)}쪽까지만 읽었어요")
    if len(good) < len(todo):
        notes.append("일부분은 읽지 못했어요")
    if len(text) > max_chars:
        text = text[:max_chars]
        notes.append(f"앞쪽 {max_chars:,}자까지만 썼어요")
    return FileText(text=text, note=", ".join(notes) or None, read_by="ai"), usage


__all__ = ["transcribe_pdf", "PageText", "MAX_SLICES"]
