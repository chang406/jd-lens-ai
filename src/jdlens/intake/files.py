"""올린 파일(PDF·Word·txt·md)에서 글자를 꺼낸다 (DECISION A41). LLM·네트워크·디스크를 쓰지 않는다.

- 읽을 수 없으면 `FileReadError`(사용자에게 보여도 되는 안내)만 던진다.
- 상한: PDF 쪽 수·쪽당 내용 크기·시간, Word 압축을 푼 크기. 넘치면 앞쪽까지만 읽고 `note`에 남기거나 거절한다.
- PDF는 줄바꿈이 화면 폭에서 생긴다. `unwrap_lines`가 폭 때문에 꺾인 줄만 다시 잇는다.
"""
from __future__ import annotations

import io
import re
import time
import unicodedata
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from xml.etree import ElementTree

from jdlens.intake.posting import _BULLET_RE, _heading_of

TEXT_EXTS = (".txt", ".md")
ALLOWED_LABEL = "PDF, Word(.docx), txt, md"

PDF_MAX_PAGES = 60
PDF_TIME_BUDGET_S = 5.0
# 한 쪽의 (압축 푼) 내용 스트림 + 폼 XObject 합계 상한. 글자 추출 시간은 이 크기에 비례하므로,
# 작은 파일이 수 MB로 풀리는 "PDF 폭탄"은 추출을 시작하기 전에 거른다.
PDF_MAX_PAGE_CONTENT_BYTES = 2 * 1024 * 1024
DOCX_MAX_XML_BYTES = 8 * 1024 * 1024

SAVE_AS_PDF = "PDF로 저장해서 올리거나 내용을 복사해 붙여넣어 주세요."
_HELP_BY_EXT = {
    **dict.fromkeys((".hwp", ".hwpx"), f"한글 파일은 아직 바로 읽지 못해요. {SAVE_AS_PDF}"),
    ".doc": f"예전 Word 형식(.doc)은 읽지 못해요. .docx나 {SAVE_AS_PDF}",
    **dict.fromkeys((".ppt", ".pptx", ".key", ".pages"), f"이 형식은 아직 바로 읽지 못해요. {SAVE_AS_PDF}"),
    **dict.fromkeys((".gif", ".heic"), "이 이미지 형식은 읽지 못해요. PNG나 JPG 캡처로 올려 주세요."),
}

# 화면 캡처 이미지 (A60): 코드로는 글자를 꺼낼 수 없어 AI 모드에서만 AI가 옮겨 적는다.
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")
IMAGE_MAX_PIXELS = 40_000_000  # 1920×20,000 정도. 압축이 크게 풀리는 "이미지 폭탄"은 풀기 전에 거른다
IMAGE_JPEG_QUALITY = 90  # 작은 본문 글자가 뭉개지지 않는 값
IMAGE_NEEDS_AI = "캡처 이미지는 AI 모드에서만 읽어요. 공고 내용을 글로 붙여넣어 주세요."


class FileReadError(Exception):
    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


class NoTextError(FileReadError):
    """PDF를 열었지만 꺼낼 글자가 없다 (스캔·이미지). AI 모드면 이미지로 읽어 볼 수 있다 (A44)."""


@dataclass
class FileText:
    text: str
    title: str | None = None
    note: str | None = None  # 앞쪽까지만 읽었을 때
    read_by: str = "code"  # code | ai (이미지로 된 PDF를 AI가 옮겨 적음)
    image_based: bool = False  # 글자가 조금 있지만 대부분 이미지인 PDF


def extension(name: str) -> str:
    m = re.search(r"\.[A-Za-z0-9]{1,8}$", name)
    return m.group(0).lower() if m else ""


def pdf_available() -> bool:
    try:
        import pypdf  # noqa: F401
    except ImportError:
        return False
    return True


# ---------------------------------------------------------------- 글자 정리

_LIGATURES = str.maketrans({"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl"})
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean_chars(text: str) -> str:
    """글꼴 표 때문에 공백이 제어 문자(U+0001 등)로 나오는 PDF, 자모로 풀린 한글(맥), 붙은 글자(ﬁ)를 바로잡는다."""
    text = _CONTROL_RE.sub(" ", text.replace("\r\n", "\n").replace("\r", "\n"))
    return unicodedata.normalize("NFC", text.translate(_LIGATURES))


# 브라우저에서 "PDF로 저장"하면 쪽마다 붙는 머리말(날짜 시각 제목)과 꼬리말(주소 n/m)
_PRINT_HEAD_RE = re.compile(
    r"^\d{2,4}\s?[./]\s?\d{1,2}\s?[./]\s?\d{1,4}\.?,?\s{0,3}(?:오전|오후)?\s{0,3}\d{1,2}:\d{2}(?:\s?[AP]M)?\s{0,3}(.{0,300})$")
_PRINT_FOOT_RE = re.compile(r"^(?:https?|file)://\S{1,2000}\s{1,5}\d{1,3}/\d{1,3}$")


def _drop_print_marks(lines: list[str]) -> tuple[list[str], str | None]:
    """꼬리말(주소 n/m)이 있는 PDF만 브라우저 인쇄물로 보고 머리말·꼬리말을 뺀다. (남은 줄, 페이지 제목)."""
    if not any(_PRINT_FOOT_RE.match(ln) for ln in lines):
        return lines, None
    title: str | None = None
    out: list[str] = []
    for ln in lines:
        if _PRINT_FOOT_RE.match(ln):
            continue
        m = _PRINT_HEAD_RE.match(ln)
        if m:
            title = title or m.group(1).strip() or None
            continue
        out.append(ln)
    return out, title


def _width(s: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in s)


_WRAP_MIN_WIDTH = 50  # 가장 긴 줄도 이보다 좁으면 (짧은 목록뿐이면) 잇지 않는다
_WRAP_FILL = 0.93


def unwrap_lines(lines: list[str]) -> list[str]:
    """화면 폭에서 꺾인 줄을 다시 잇는다.

    다음 줄의 첫 단어까지 넣으면 가장 긴 줄의 폭을 채울 때만 "폭 때문에 꺾였다"고 본다.
    문장이 끝난 줄, 제목 앞뒤, 글머리표로 시작하는 줄은 잇지 않는다.
    """
    full = max((_width(ln) for ln in lines if "://" not in ln), default=0)
    if full < _WRAP_MIN_WIDTH:
        return lines
    out: list[str] = []
    prev = ""  # 바로 앞의 원래 줄 (이어 붙이기 전)
    for ln in lines:
        first = ln.split(None, 1)[0] if ln.strip() else ""
        if (
            out and prev and first
            and prev[-1] not in ".!?:;。"
            and _width(prev) + 1 + _width(first) >= full * _WRAP_FILL
            and not _BULLET_RE.match(ln) and _heading_of(ln) is None and _heading_of(prev) is None
        ):
            out[-1] = f"{out[-1]} {ln}"
        else:
            out.append(ln)
        prev = ln
    return out


# ---------------------------------------------------------------- 형식별 읽기


def decode_text(data: bytes) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):  # 메모장 "유니코드" 저장
        return data.decode("utf-16", errors="replace")
    for enc in ("utf-8-sig", "cp949"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


SPARSE_CHARS_PER_PAGE = 40  # 쪽마다 이보다 적고 이미지가 있으면 쪽 번호·꼬리말만 글자인 PDF로 본다


def _has_image(page: Any) -> bool:
    try:
        xobjs = page["/Resources"]["/XObject"]
        return any(ref.get_object().get("/Subtype") == "/Image" for ref in list(xobjs.values())[:200])
    except (KeyError, TypeError, AttributeError):
        return False


def _page_content_bytes(page: Any) -> int:
    total = 0
    contents = page.get_contents()
    if contents is not None:
        total += len(contents.get_data())
    try:
        xobjs = page["/Resources"]["/XObject"]
    except (KeyError, TypeError):
        return total
    for ref in list(xobjs.values())[:200]:
        obj = ref.get_object()
        if obj.get("/Subtype") == "/Form":
            total += len(obj.get_data())
        if total > PDF_MAX_PAGE_CONTENT_BYTES:
            break
    return total


def read_pdf(
    data: bytes,
    max_chars: int,
    *,
    max_pages: int = PDF_MAX_PAGES,
    time_budget_s: float = PDF_TIME_BUDGET_S,
    clock: Callable[[], float] = time.monotonic,
) -> FileText:
    """PDF 글자 추출. 쪽 수·쪽당 내용 크기·전체 시간·글자 수에 상한을 두고, 넘으면 거기서 멈춘다."""
    if not pdf_available():
        raise FileReadError("PDF를 읽을 수 없는 서버입니다. 내용을 복사해 붙여넣거나 .txt/.md 파일로 올려 주세요.", 415)
    import pypdf

    t0 = clock()
    parts: list[str] = []
    total = 0
    note: str | None = None
    images = 0
    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise FileReadError("암호가 걸린 PDF예요. 암호를 풀어 다시 저장하거나 내용을 복사해 붙여넣어 주세요.")
        n_pages = len(reader.pages)
        for i in range(n_pages):
            if i >= max_pages or clock() - t0 > time_budget_s:
                if not parts:
                    raise FileReadError("PDF를 읽는 데 시간이 너무 오래 걸립니다. 내용을 복사해 붙여넣어 주세요.", 413)
                note = f"{n_pages}쪽 중 앞쪽 {i}쪽까지만 읽었어요"
                break
            page = reader.pages[i]
            if _page_content_bytes(page) > PDF_MAX_PAGE_CONTENT_BYTES:
                raise FileReadError("PDF 내용이 너무 큽니다. 필요한 부분만 복사해 붙여넣어 주세요.", 413)
            text = page.extract_text() or ""
            parts.append(text)
            images += _has_image(page)
            total += len(text) + 1
            if total > max_chars:  # 어차피 길이 상한에 걸린다: 더 읽지 않는다
                if i + 1 < n_pages:
                    note = f"{n_pages}쪽 중 앞쪽 {i + 1}쪽까지만 읽었어요"
                break
    except FileReadError:
        raise
    except Exception as e:  # 깨진 PDF, 지원하지 않는 암호화 등
        raise FileReadError("PDF에서 글자를 읽지 못했습니다. 내용을 복사해 붙여넣어 주세요.") from e
    lines = [ln.strip() for ln in clean_chars("\n".join(parts)).split("\n")]
    lines, title = _drop_print_marks([ln for ln in lines if ln])
    text = "\n".join(unwrap_lines(lines))
    if not text.strip():
        raise NoTextError("글자가 들어 있지 않은 PDF예요(스캔·이미지로 만든 파일). 내용을 글로 붙여넣어 주세요.")
    sparse = images * 2 > len(parts) and len(text) < SPARSE_CHARS_PER_PAGE * len(parts)
    return FileText(text=text, title=title, note=note, image_based=sparse)


def read_docx(data: bytes) -> FileText:
    """Word(.docx) 본문의 문단을 한 줄씩. 압축을 푼 크기를 먼저 묶고, DTD가 있는 XML은 열지 않는다."""
    bad = FileReadError("Word 파일에서 글자를 읽지 못했습니다. 내용을 복사해 붙여넣어 주세요.")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z, z.open("word/document.xml") as f:
            xml = f.read(DOCX_MAX_XML_BYTES + 1)
    except Exception as e:  # zip이 아님, 본문 없음, 암호, 깨진 압축
        raise bad from e
    if len(xml) > DOCX_MAX_XML_BYTES:
        raise FileReadError("Word 파일 내용이 너무 큽니다. 필요한 부분만 복사해 붙여넣어 주세요.", 413)
    if b"<!DOCTYPE" in xml or b"<!ENTITY" in xml or xml[:2] in (b"\xff\xfe", b"\xfe\xff"):
        raise bad
    lines: list[str] = []
    buf: list[str] = []
    skip = 0  # 글상자는 같은 내용이 mc:Fallback에 한 번 더 들어 있다

    def flush() -> None:
        lines.extend(part.strip() for part in "".join(buf).split("\n"))
        buf.clear()

    try:
        for event, el in ElementTree.iterparse(io.BytesIO(xml), events=("start", "end")):
            tag = el.tag.rsplit("}", 1)[-1] if isinstance(el.tag, str) else ""
            if tag == "Fallback":
                skip += 1 if event == "start" else -1
            elif skip:
                continue
            elif tag == "p":
                flush()
            elif event == "end" and tag == "t":
                buf.append(el.text or "")
            elif event == "end" and tag in ("tab", "br", "cr"):
                buf.append(" " if tag == "tab" else "\n")
            if event == "end":
                el.clear()
    except ElementTree.ParseError as e:
        raise bad from e
    flush()
    text = clean_chars("\n".join(ln for ln in lines if ln))
    if not text.strip():
        raise FileReadError("Word 파일에 읽을 글자가 없어요. 내용을 글로 붙여넣어 주세요.")
    return FileText(text=text)


def image_available() -> bool:
    try:
        import PIL  # noqa: F401
    except ImportError:
        return False
    return True


def image_to_pdf(data: bytes) -> bytes:
    """캡처 이미지를 같은 크기의 한 쪽 PDF로 감싼다. 이미지 PDF와 같은 AI 읽기(조각 나누기·잇기)를 쓰기 위해서다."""
    if not image_available():
        raise FileReadError(IMAGE_NEEDS_AI, 415)
    from PIL import Image

    bad = FileReadError("이미지를 열지 못했어요. PNG나 JPG로 다시 저장해 올려 주세요.")
    try:
        with Image.open(io.BytesIO(data)) as im:
            w, h = im.size  # 머리말만 읽은 크기: 픽셀을 풀기 전에 상한을 본다
            if w < 1 or h < 1 or w * h > IMAGE_MAX_PIXELS:
                raise FileReadError("이미지가 너무 커요. 공고 본문 부분만 나눠 캡처해 주세요.", 413)
            im.seek(0)
            if im.mode in ("RGBA", "LA", "P"):
                rgba = im.convert("RGBA")
                rgb = Image.new("RGB", rgba.size, "white")  # 투명한 곳은 흰 바탕으로
                rgb.paste(rgba, mask=rgba.getchannel("A"))
            else:
                rgb = im.convert("RGB")
            buf = io.BytesIO()
            rgb.save(buf, "PDF", resolution=72.0, quality=IMAGE_JPEG_QUALITY)  # 72dpi: 1픽셀 = 1pt
            return buf.getvalue()
    except FileReadError:
        raise
    except Exception as e:  # 깨진 파일, 확장자만 이미지인 파일, Pillow의 폭탄 경고 등
        raise bad from e


def read_file(name: str, data: bytes, max_chars: int, *, time_budget_s: float = PDF_TIME_BUDGET_S) -> FileText:
    """파일 이름의 확장자로 형식을 골라 읽는다. 못 읽으면 FileReadError."""
    ext = extension(name)
    if ext == ".pdf":
        return read_pdf(data, max_chars, time_budget_s=time_budget_s)
    if ext == ".docx":
        return read_docx(data)
    if ext in IMAGE_EXTS:
        raise NoTextError(IMAGE_NEEDS_AI, 415)  # AI 모드면 웹 층이 image_to_pdf → AI 읽기로 넘긴다
    if ext in TEXT_EXTS:
        text = clean_chars(decode_text(data))
        if not text.strip():
            raise FileReadError("파일이 비어 있어요.")
        return FileText(text=text)
    raise FileReadError(_HELP_BY_EXT.get(ext, f"지원하지 않는 파일 형식입니다. {ALLOWED_LABEL} 파일을 올려 주세요."), 415)
