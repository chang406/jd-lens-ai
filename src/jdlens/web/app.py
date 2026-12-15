"""F10 웹 서비스: FastAPI JSON API + 정적 한 페이지 화면 (PRD F10·F11, DECISION A4).

- 서버는 사용자 데이터를 저장하지 않는다. 내 자료·공고는 요청 처리 중 메모리에서만 쓰고,
  업로드 파일도 디스크에 쓰지 않는다 (요청 크기 상한 1MB < 멀티파트 스풀 기준 1MB).
- 로그에는 경로·상태·소요 시간·모드만 남긴다. 요청 본문은 남기지 않는다.
- 예외 내용·트레이스백은 응답에 싣지 않는다.
"""
from __future__ import annotations

import io
import logging
import os
import re
import time
import unicodedata
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from jdlens.ai.provider import WebTools, make_provider
from jdlens.config import Settings
from jdlens.engine.materials import join_materials
from jdlens.intake.fetch import FetchResult, fetch_url
from jdlens.intake.posting import MAX_SENTENCE_CHARS, parse_posting
from jdlens.models import AnalyzeOptions, MaterialSource, Posting, Report
from jdlens.web.ratelimit import SlidingWindowLimiter, client_key

VERSION = "1.0.0"
STATIC_DIR = Path(__file__).parent / "static"

MAX_JSON_BYTES = 2 * 1024 * 1024
# Starlette 멀티파트는 1MB를 넘는 파일을 임시 파일로 옮긴다. 그보다 작게 막아 디스크에 쓰지 않는다.
MAX_UPLOAD_BYTES = 1024 * 1024 - 64 * 1024
MAX_FILES = 5
MAX_QUESTION_CHARS = 500
MAX_URL_CHARS = 2048
# 공고 문장 수 상한. 신호 묶기는 고유 문장 쌍마다 비교하므로 문장 수의 제곱으로 느려진다
# (실제 공고는 보통 100문장 이하). 50,000자 안에 짧은 줄 수천 개를 넣는 요청이 워커를 오래 잡지 못하게 한다.
MAX_SENTENCES = 300
TEXT_EXTS = {".txt", ".md"}
# 대화는 분석보다 가볍고 여러 번 묻는 것이 보통이다: 분석과 따로 세고, 한도를 3배로 둔다.
CHAT_RATE_MULTIPLIER = 3
MD_SLUG_MAX = 40

log = logging.getLogger("jdlens.web")

ProviderFactory = Callable[[Settings], Any]
Fetcher = Callable[[str], FetchResult]

MSG = {
    "server": "일시적인 오류로 처리하지 못했습니다. 잠시 뒤 다시 시도해 주세요.",
    "rate": "요청이 너무 많습니다. {secs}초 뒤에 다시 시도해 주세요.",
    "too_big": "요청이 너무 큽니다.",
    "one_of": "공고 URL과 공고 텍스트 중 하나만 넣어 주세요.",
    "empty": "공고 내용이 비어 있습니다.",
    "no_fetch": "이 서버에서는 URL 가져오기가 꺼져 있습니다. 공고 내용을 복사해 텍스트 칸에 붙여넣어 주세요.",
    "fetch_fail": "공고 페이지를 가져오지 못했습니다. 공고 내용을 복사해 텍스트 칸에 붙여넣어 주세요.",
    "fetch_reason": "이 주소는 가져올 수 없어요. 공고 텍스트를 붙여넣어 주세요.",
    "invalid": "입력 형식이 올바르지 않습니다.",
    "not_found": "찾을 수 없는 주소입니다.",
    "method": "허용되지 않는 요청 방식입니다.",
    "pdf": "PDF를 읽을 수 없는 서버입니다. 내용을 복사해 붙여넣거나 .txt/.md 파일로 올려 주세요.",
    "file_type": "지원하지 않는 파일 형식입니다. .txt, .md, .pdf 파일만 올릴 수 있습니다.",
}


class ApiError(Exception):
    def __init__(self, status: int, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.extra = extra


# ---------------------------------------------------------------- 요청 모델


class AnalyzeRequest(BaseModel):
    url: str | None = None
    text: str | None = None
    materials: str | None = None
    want_proposals: bool = True
    want_trends: bool = False
    company: str | None = Field(default=None, max_length=100)


class ChatRequest(BaseModel):
    posting: Posting
    question: str


class ReportMdRequest(BaseModel):
    report: Report


# ---------------------------------------------------------------- 도우미


def _pdf_available() -> bool:
    try:
        import pypdf  # noqa: F401
    except ImportError:
        return False
    return True


def _decode_text(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp949"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


PDF_MAX_PAGES = 30
PDF_TIME_BUDGET_S = 5.0
# 한 쪽의 (압축 푼) 내용 스트림 + 폼 XObject 합계 상한. 글자 추출 시간은 이 크기에 비례하므로,
# 작은 파일이 수 MB로 풀리는 "PDF 폭탄"은 추출을 시작하기 전에 거른다.
PDF_MAX_PAGE_CONTENT_BYTES = 2 * 1024 * 1024


class _PdfTooBig(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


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


def _pdf_text(
    data: bytes,
    max_chars: int,
    *,
    max_pages: int = PDF_MAX_PAGES,
    time_budget_s: float = PDF_TIME_BUDGET_S,
    clock: Callable[[], float] = time.monotonic,
) -> str:
    """PDF 글자 추출. 쪽 수·쪽당 내용 크기·전체 시간에 상한을 두고, 글자가 max_chars를 넘으면 멈춘다."""
    import pypdf

    t0 = clock()
    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
        n_pages = len(reader.pages)
        if n_pages > max_pages:
            raise _PdfTooBig(f"PDF는 {max_pages}쪽까지 읽을 수 있습니다. 필요한 부분만 복사해 붙여넣어 주세요.")
        parts: list[str] = []
        total = 0
        for i in range(n_pages):
            if clock() - t0 > time_budget_s:
                raise _PdfTooBig("PDF를 읽는 데 시간이 너무 오래 걸립니다. 내용을 복사해 붙여넣어 주세요.")
            page = reader.pages[i]
            if _page_content_bytes(page) > PDF_MAX_PAGE_CONTENT_BYTES:
                raise _PdfTooBig("PDF 내용이 너무 큽니다. 필요한 부분만 복사해 붙여넣어 주세요.")
            text = page.extract_text() or ""
            parts.append(text)
            total += len(text) + 1
            if total > max_chars:  # 어차피 길이 검사에서 거절된다: 더 읽지 않는다
                break
        if clock() - t0 > time_budget_s:
            raise _PdfTooBig("PDF를 읽는 데 시간이 너무 오래 걸립니다. 내용을 복사해 붙여넣어 주세요.")
        return "\n".join(parts)
    except _PdfTooBig as e:
        raise ApiError(413, e.message) from None
    except Exception as e:  # 깨진 PDF 등
        raise ApiError(422, "PDF에서 글자를 읽지 못했습니다. 내용을 복사해 붙여넣어 주세요.") from e


def _fetch_error_kind(error: str | None) -> str:
    """로그용 수집 실패 종류. URL·주소 같은 값은 버리고 사유의 머리말만 남긴다."""
    if not error:
        return "empty body"
    if error.startswith("수집 실패: "):  # 뒤는 예외 클래스 이름뿐
        return error[:60]
    return error.split(":", 1)[0][:40]


def _safe_name(name: str | None) -> str:
    base = os.path.basename((name or "").replace("\\", "/")) or "파일"
    return re.sub(r"[\x00-\x1f]", "", base)[:80]


def _slug(value: str, *, ascii_only: bool) -> str:
    """파일 이름용 조각. ascii_only면 영문·숫자만 남긴다 (한글 제목이면 빈 문자열이 될 수 있다)."""
    v = unicodedata.normalize("NFKC", value).lower()
    if ascii_only:
        v = unicodedata.normalize("NFKD", v).encode("ascii", "ignore").decode("ascii")
        v = re.sub(r"[^a-z0-9]+", "-", v)
    else:
        v = re.sub(r"[^\w]+", "-", v)
    v = v.strip("-_")[:MD_SLUG_MAX].strip("-_")
    return v if sum(ch.isalnum() for ch in v) >= 2 else ""


def md_filenames(report: Report) -> tuple[str, str]:
    """Markdown 내려받기 이름: (ASCII 이름, UTF-8 이름). jd-lens-<제목 조각>-<YYYYMMDD>.md.

    제목이 없으면 공고 첫 문장을 쓴다. 영문·숫자가 없으면 ASCII 이름은 jd-lens-report-<날짜>.md.
    """
    source = (report.posting.title or "").strip()
    if not source and report.posting.sentences:
        source = report.posting.sentences[0].text
    source = source[:200]
    day = report.generated_at.strftime("%Y%m%d")
    a = _slug(source, ascii_only=True)
    u = _slug(source, ascii_only=False)
    ascii_name = f"jd-lens-{a}-{day}.md" if a else f"jd-lens-report-{day}.md"
    utf8_name = f"jd-lens-{u}-{day}.md" if u else ascii_name
    return ascii_name, utf8_name


def _content_disposition(ascii_name: str, utf8_name: str) -> str:
    return f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(utf8_name, safe="")}'


_URL_LINE = re.compile(r"^\s*<?(https?://[^\s<>]{4,2000})>?\s*$")
MAX_MATERIAL_URLS = 3
MIN_MATERIAL_URL_CHARS = 200
MAX_MATERIAL_URL_CHARS = 20_000  # 링크 하나에서 쓰는 최대 글자 (자료 전체 한도와 AI 비용을 지키려고)  # 이보다 짧으면 로그인·자바스크립트 화면으로 보고 '읽지 못함'


def _host(url: str) -> str:
    from urllib.parse import urlsplit

    return urlsplit(url).hostname or url[:60]


def _clean(s: str | None) -> str | None:
    if s is None:
        return None
    s = s.strip()
    return s or None


# ---------------------------------------------------------------- 앱


def _basic_ok(header: str, user: str, password: str) -> bool:
    """HTTP Basic 헤더가 user/password와 맞는지 상수 시간으로 비교한다."""
    import base64
    import binascii
    import secrets

    scheme, _, token = header.partition(" ")
    if scheme.lower() != "basic" or not token:
        return False
    try:
        raw = base64.b64decode(token.strip(), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError):
        return False
    u, sep, p = raw.partition(":")
    if not sep:
        return False
    ok_u = secrets.compare_digest(u.encode(), user.encode())
    ok_p = secrets.compare_digest(p.encode(), password.encode())
    return ok_u and ok_p


def create_app(
    settings: Settings | None = None,
    provider_factory: ProviderFactory | None = None,
    fetcher: Fetcher | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    fetch: Fetcher = fetcher or (lambda u: fetch_url(u))
    if provider_factory is None:
        def provider_factory(s: Settings) -> Any:  # noqa: E306
            return make_provider(s, fetcher=fetch)
    make: ProviderFactory = provider_factory
    trust_proxy = os.environ.get("JDLENS_TRUST_PROXY", "").strip().lower() in {"1", "true", "yes", "on"}
    limiter = SlidingWindowLimiter(settings.rate_limit_per_min, 60.0)
    chat_limiter = SlidingWindowLimiter(settings.rate_limit_per_min * CHAT_RATE_MULTIPLIER, 60.0)

    app = FastAPI(title="JD-Lens", version=VERSION, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.state.limiter = limiter
    app.state.chat_limiter = chat_limiter

    # ---------------- 미들웨어 (마지막에 추가한 것이 가장 바깥)

    @app.middleware("http")
    async def guard(request: Request, call_next):  # type: ignore[no-untyped-def]
        path = request.url.path
        if path.startswith("/api/"):
            bucket = chat_limiter if path == "/api/chat" else limiter
            ok, retry = bucket.hit(client_key(
                request.client.host if request.client else None,
                request.headers.get("x-forwarded-for"),
                trust_proxy,
            ))
            if not ok:
                secs = max(1, int(retry + 0.999))
                return JSONResponse(
                    {"error": MSG["rate"].format(secs=secs), "retry_after": secs}, status_code=429,
                    headers={"Retry-After": str(secs)},
                )
            if request.method == "POST":
                cap = MAX_UPLOAD_BYTES if path == "/api/analyze/upload" else MAX_JSON_BYTES
                raw_len = request.headers.get("content-length")
                if raw_len is None:
                    return JSONResponse({"error": "요청 길이(Content-Length)가 필요합니다."}, status_code=411)
                try:
                    n = int(raw_len)
                except ValueError:
                    return JSONResponse({"error": MSG["invalid"]}, status_code=400)
                if n > cap:
                    msg = MSG["too_big"]
                    if path == "/api/analyze/upload":
                        msg = "올린 파일이 너무 큽니다(합계 약 1MB까지). 내용을 복사해 붙여넣어 주세요."
                    return JSONResponse({"error": msg}, status_code=413)
        return await call_next(request)

    # 접속 비밀번호 (선택). JDLENS_ACCESS_PASSWORD가 있으면 /healthz 빼고 모두 HTTP Basic 인증.
    access_pw = os.environ.get("JDLENS_ACCESS_PASSWORD", "")
    access_user = os.environ.get("JDLENS_ACCESS_USER", "").strip() or "jdlens"

    @app.middleware("http")
    async def access_gate(request: Request, call_next):  # type: ignore[no-untyped-def]
        if access_pw and request.url.path != "/healthz":
            if not _basic_ok(request.headers.get("authorization", ""), access_user, access_pw):
                return Response(
                    "접속 비밀번호가 필요합니다.", status_code=401, media_type="text/plain; charset=utf-8",
                    headers={"WWW-Authenticate": 'Basic realm="JD-Lens", charset="UTF-8"'},
                )
        return await call_next(request)

    @app.middleware("http")
    async def headers_and_log(request: Request, call_next):  # type: ignore[no-untyped-def]
        t0 = time.perf_counter()
        request.state.mode = "-"
        try:
            response = await call_next(request)
        except Exception as e:  # 미들웨어 아래에서 새어 나온 예외
            log.error("unhandled %s on %s", type(e).__name__, request.url.path)
            response = JSONResponse({"error": MSG["server"]}, status_code=500)
        h = response.headers
        h["X-Content-Type-Options"] = "nosniff"
        h["Referrer-Policy"] = "no-referrer"
        h["X-Frame-Options"] = "DENY"
        h["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; "
            "frame-ancestors 'none'; form-action 'self'"
        )
        h["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        h["Cross-Origin-Opener-Policy"] = "same-origin"
        if request.url.path.startswith("/api/"):
            h["Cache-Control"] = "no-store"
        # 본문은 남기지 않는다 (내 자료는 개인정보).
        log.info(
            "%s %s %s %.0fms mode=%s", request.method, request.url.path, response.status_code,
            (time.perf_counter() - t0) * 1000, getattr(request.state, "mode", "-"),
        )
        return response

    # ---------------- 오류 처리

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse({"error": exc.message, **exc.extra}, status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        # 입력값(input)을 되돌려 보내지 않는다: 위치만.
        fields = [".".join(str(p) for p in err.get("loc", ())) for err in exc.errors()][:10]
        return JSONResponse({"error": MSG["invalid"], "fields": fields}, status_code=422)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        msg = {404: MSG["not_found"], 405: MSG["method"]}.get(exc.status_code, MSG["invalid"])
        return JSONResponse({"error": msg}, status_code=exc.status_code)

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        log.error("error %s on %s", type(exc).__name__, request.url.path)
        return JSONResponse({"error": MSG["server"]}, status_code=500)

    # ---------------- 공통 처리

    def _guarded(fn: Callable[[], Any]) -> Any:
        """내부 오류는 종류만 로그에 남기고 사용자에게는 일반 안내만 보낸다."""
        try:
            return fn()
        except ApiError:
            raise
        except Exception as e:
            log.error("internal %s", type(e).__name__)
            raise ApiError(500, MSG["server"]) from None

    def _mode_available() -> str:
        return "ai" if settings.ai_enabled else "basic"

    def _check_len(value: str | None, label: str) -> None:
        if value is not None and len(value) > settings.max_input_chars:
            raise ApiError(413, f"{label}이(가) 너무 깁니다. {settings.max_input_chars:,}자 이하로 줄여 주세요.")

    def _check_sentences(posting: Posting) -> None:
        if len(posting.sentences) > MAX_SENTENCES:
            raise ApiError(413, f"공고 문장이 너무 많습니다({MAX_SENTENCES}문장까지). 직무와 관련된 부분만 붙여넣어 주세요.")
        if any(len(s.text) > MAX_SENTENCE_CHARS for s in posting.sentences):
            raise ApiError(413, "공고 문장이 너무 깁니다.")

    def _trimmer() -> Any:
        """붙여넣은 페이지에서 공고 본문을 고르는 가벼운 모델 (A34). 기본 모드면 None."""
        try:
            return make(settings.model_copy(update={"model": settings.trim_model}))
        except Exception:  # noqa: BLE001 — 정제 공급자를 못 만들면 규칙으로만 자른다
            return None

    def _posting_from(url: str | None, text: str | None) -> tuple[Posting, list[str]]:
        """(공고, 안내). 텍스트는 페이지 전체 복붙으로 보고 정제한다 (A34). 원문은 저장·기록하지 않는다."""
        from jdlens import pipeline

        url, text = _clean(url), _clean(text)
        if (url is None) == (text is None):
            raise ApiError(400, MSG["one_of"])
        notices: list[str] = []
        if text is not None:
            _check_len(text, "공고 텍스트")
            posting, notices = pipeline.intake_paste(text, provider_factory=_trimmer)
        else:
            assert url is not None
            if len(url) > MAX_URL_CHARS:
                raise ApiError(400, "URL이 너무 깁니다.")
            if not settings.allow_fetch:
                raise ApiError(400, MSG["no_fetch"], need_text=True)
            fr = fetch(url)
            if fr.error or not fr.text.strip():
                # 자세한 사유(해석된 IP 등 내부 정보)는 응답에 싣지 않고 종류만 서버 로그에 남긴다.
                log.info("fetch failed: %s", _fetch_error_kind(fr.error))
                raise ApiError(422, MSG["fetch_fail"], need_text=True, reason=MSG["fetch_reason"])
            body = fr.text[: settings.max_input_chars]
            posting = parse_posting(body, source_url=fr.final_url or url, title=fr.title)
            posting.fetched_at = fr.fetched_at
        if not posting.sentences:
            raise ApiError(422, MSG["empty"], need_text=url is not None)
        _check_sentences(posting)
        return posting, notices

    def _read_material_urls(text: str) -> tuple[str, list[MaterialSource]]:
        """자료 안의 '링크만 있는 줄'을 읽어 본문으로 바꾼다. 못 읽은 링크는 줄을 빼고 이유를 남긴다."""
        out: list[str] = []
        sources: list[MaterialSource] = []
        for line in text.split("\n"):
            m = _URL_LINE.match(line)
            if not m:
                out.append(line)
                continue
            url = m.group(1)
            name = url[:300]
            if len([x for x in sources]) >= MAX_MATERIAL_URLS:
                sources.append(MaterialSource(kind="url", name=name, status="failed",
                                              reason=f"링크는 {MAX_MATERIAL_URLS}개까지만 읽어요"))
                continue
            if not settings.allow_fetch:
                sources.append(MaterialSource(kind="url", name=name, status="failed",
                                              reason="이 서버는 링크 읽기가 꺼져 있어요"))
                continue
            fr = fetch(url)
            body = (fr.text or "").strip()
            if fr.error or not body:
                log.info("material fetch failed: %s", _fetch_error_kind(fr.error))
                sources.append(MaterialSource(kind="url", name=name, status="failed",
                                              reason="페이지를 열지 못했어요"))
                continue
            if len(body) < MIN_MATERIAL_URL_CHARS:
                sources.append(MaterialSource(kind="url", name=name, status="failed", chars=len(body),
                                              reason="읽을 글이 거의 없어요 (로그인이 필요하거나 화면을 스크립트로 그리는 페이지일 수 있어요)"))
                continue
            title = (fr.title or "").strip()[:200] or None
            clipped = len(body) > MAX_MATERIAL_URL_CHARS
            body = body[:MAX_MATERIAL_URL_CHARS]
            sources.append(MaterialSource(kind="url", name=name, status="read", chars=len(body), title=title,
                                          reason=f"앞쪽 {MAX_MATERIAL_URL_CHARS:,}자까지만 읽었어요" if clipped else None))
            out.append(f"[자료: {title or _host(url)}]")
            out.append(body)
        return "\n".join(out), sources

    def _prepare_materials(items: list[tuple[str, str, str]]) -> tuple[str | None, list[MaterialSource], list[str]]:
        """items: (종류, 이름, 본문). 링크를 읽고, 무엇을 얼마나 읽었는지 함께 돌려준다."""
        sources: list[MaterialSource] = []
        bodies: list[tuple[str, str]] = []
        for kind, name, body in items:
            expanded, url_sources = _read_material_urls(body)
            rest = expanded.strip()
            # 링크만 붙여넣었으면 '붙여넣은 글' 항목은 따로 세지 않는다.
            only_urls = bool(url_sources) and not any(
                ln.strip() and not _URL_LINE.match(ln) for ln in body.split("\n"))
            if not only_urls:
                plain = sum(len(ln) for ln in body.split("\n") if ln.strip() and not _URL_LINE.match(ln))
                sources.append(MaterialSource(kind=kind, name=name[:300], status="read" if plain else "failed",  # type: ignore[arg-type]
                                              chars=plain, reason=None if plain else "읽을 글이 없어요"))
            sources.extend(url_sources)
            if rest:
                bodies.append((name, rest))
        if not bodies:
            text = None
        elif len(bodies) == 1 and items[0][0] == "text" and len(items) == 1:
            text = bodies[0][1]
        else:
            text = join_materials(bodies)
        notices = [
            f"포트폴리오 링크를 읽지 못했어요: {_host(s.name)} ({s.reason}). 내용을 복사해 붙여넣거나 PDF로 올려 주세요."
            for s in sources if s.kind == "url" and s.status == "failed"
        ]
        return text, sources, notices

    def _run_analyze(request: Request, posting: Posting, materials: str | None, req: AnalyzeRequest,
                     items: list[tuple[str, str, str]] | None = None,
                     intake_notices: list[str] | None = None) -> dict:
        from jdlens import pipeline  # 지연 import: 파이프라인 모듈 교체·테스트가 쉽도록

        if items is None:
            items = [("text", "붙여넣은 글", materials)] if _clean(materials) else []
        materials, sources, url_notices = _prepare_materials(items)
        _check_len(materials, "내 자료")
        options = AnalyzeOptions(
            want_proposals=req.want_proposals,
            want_trends=req.want_trends,
            company=_clean(req.company),
        )
        provider = make(settings)
        web = provider if (provider is not None and req.want_trends and isinstance(provider, WebTools)) else None
        request.state.mode = "ai" if provider is not None else "basic"
        report = _guarded(lambda: pipeline.analyze(posting, _clean(materials), options, provider=provider, web=web))
        report.material_sources = sources
        report.notices = (intake_notices or []) + url_notices + report.notices
        return report.model_dump(mode="json")

    # ---------------- 경로

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok", "mode": _mode_available(), "version": VERSION, "dev": settings.dev_mode}

    @app.post("/api/analyze")
    def analyze(req: AnalyzeRequest, request: Request) -> JSONResponse:
        _check_len(req.materials, "내 자료")
        posting, intake_notices = _posting_from(req.url, req.text)
        return JSONResponse(_run_analyze(request, posting, req.materials, req, intake_notices=intake_notices))

    @app.post("/api/analyze/upload")
    async def analyze_upload(
        request: Request,
        url: str | None = Form(default=None),
        text: str | None = Form(default=None),
        materials: str | None = Form(default=None),
        want_proposals: bool = Form(default=True),
        want_trends: bool = Form(default=False),
        company: str | None = Form(default=None, max_length=100),
        files: list[UploadFile] | None = File(default=None),
    ) -> JSONResponse:
        files = [f for f in (files or []) if f.filename]
        if len(files) > MAX_FILES:
            raise ApiError(400, f"파일은 {MAX_FILES}개까지 올릴 수 있습니다.")
        items: list[tuple[str, str, str]] = []
        pasted = _clean(materials)
        if pasted:
            items.append(("text", "붙여넣은 글", pasted))
        t_files = time.monotonic()
        for f in files:
            name = _safe_name(f.filename)
            ext = os.path.splitext(name)[1].lower()
            data = await f.read()
            if ext in TEXT_EXTS:
                body = _decode_text(data)
            elif ext == ".pdf":
                if not _pdf_available():
                    raise ApiError(415, MSG["pdf"])
                left = PDF_TIME_BUDGET_S - (time.monotonic() - t_files)  # 요청 안 모든 PDF가 함께 쓰는 시간
                if left <= 0:
                    raise ApiError(413, "PDF를 읽는 데 시간이 너무 오래 걸립니다. 내용을 복사해 붙여넣어 주세요.")
                body = await run_in_threadpool(
                    lambda d=data, b=left: _pdf_text(d, settings.max_input_chars, time_budget_s=b)
                )
            else:
                raise ApiError(415, MSG["file_type"])
            if body.strip():
                items.append(("file", name, body))
            else:
                items.append(("file", name, ""))
        mats = "\n".join(b for _, _, b in items) or None
        req = AnalyzeRequest(
            want_proposals=want_proposals, want_trends=want_trends, company=company
        )
        _check_len(mats, "내 자료")
        # 공고 정제(AI 호출 가능)와 파이프라인은 동기 함수: 이벤트 루프를 막지 않도록 스레드에서 돌린다.
        posting, intake_notices = await run_in_threadpool(_posting_from, url, text)
        result = await run_in_threadpool(_run_analyze, request, posting, mats, req, items, intake_notices)
        return JSONResponse(result)

    @app.post("/api/chat")
    def chat(req: ChatRequest, request: Request) -> JSONResponse:
        from jdlens import pipeline

        q = req.question.strip()
        if not q:
            raise ApiError(400, "질문을 입력해 주세요.")
        if len(q) > MAX_QUESTION_CHARS:
            raise ApiError(413, f"질문은 {MAX_QUESTION_CHARS}자 이하로 써 주세요.")
        if sum(len(s.text) for s in req.posting.sentences) > settings.max_input_chars:
            raise ApiError(413, "공고가 너무 깁니다.")
        if not req.posting.sentences:
            raise ApiError(400, MSG["empty"])
        _check_sentences(req.posting)  # 대화 요청의 공고는 클라이언트가 보낸 것: 같은 상한을 다시 건다
        provider = make(settings)
        request.state.mode = "ai" if provider is not None else "basic"
        ans = _guarded(lambda: pipeline.chat(q, req.posting, provider=provider))
        return JSONResponse(ans.model_dump(mode="json"))

    @app.post("/api/report.md")
    def report_md(req: ReportMdRequest) -> Response:
        from jdlens.report_md import to_markdown

        from jdlens.pipeline import reverify

        # 클라이언트가 보낸 리포트는 믿지 않는다: V1·V3~V7을 다시 검사한 뒤 그린다 (V2는 페이지가 없어 생략)
        md = _guarded(lambda: to_markdown(reverify(req.report), include_usage=settings.dev_mode))
        ascii_name, utf8_name = md_filenames(req.report)
        return Response(
            md.encode("utf-8"),
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": _content_disposition(ascii_name, utf8_name)},
        )

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", media_type="text/html; charset=utf-8")

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


logging.basicConfig(level=os.environ.get("JDLENS_LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s %(message)s")
app = create_app()
