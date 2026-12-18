"""F10 웹 서비스: FastAPI JSON API + 정적 한 페이지 화면 (PRD F10·F11, DECISION A4).

- 서버는 사용자 데이터를 저장하지 않는다. 내 자료·공고는 요청 처리 중 메모리에서만 쓰고,
  업로드 파일도 디스크에 쓰지 않는다 (요청 크기 상한 20MB < 멀티파트 스풀 기준).
- 로그에는 경로·상태·소요 시간·모드만 남긴다. 요청 본문은 남기지 않는다.
- 예외 내용·트레이스백은 응답에 싣지 않는다.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import threading
import time
import unicodedata
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.formparsers import MultiPartParser

from jdlens.ai.company import CompanyCache
from jdlens.ai.news import NewsCache
from jdlens.ai.provider import WebTools, make_provider
from jdlens.ai.site import normalize_site
from jdlens.ai.transcribe import transcribe_pdf
from jdlens.config import Settings
from jdlens.engine.materials import join_materials
from jdlens.intake.fetch import FetchResult, fetch_url
from jdlens.intake.files import (
    IMAGE_EXTS, PDF_TIME_BUDGET_S, FileReadError, FileText, NoTextError, extension, image_to_pdf, read_file,
)
from jdlens.intake.posting import MAX_SENTENCE_CHARS
from jdlens.intake.source import links_only, material_link, posting_body_url
from jdlens.models import AnalyzeOptions, MaterialSource, Posting, Report, Usage
from jdlens.web.ratelimit import SlidingWindowLimiter, client_key

VERSION = "1.0.0"
STATIC_DIR = Path(__file__).parent / "static"

MAX_JSON_BYTES = 2 * 1024 * 1024
# 요청 전체(공고 파일 + 내 자료 파일) 상한. 그림이 든 포트폴리오 PDF는 1MB를 쉽게 넘는다 (A41).
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
# Starlette 멀티파트는 1MB를 넘는 파일을 임시 파일로 옮긴다. 기준을 요청 상한보다 크게 올려
# 이력서가 디스크에 쓰이는 일이 없게 한다 (메모리에서만 처리).
MultiPartParser.spool_max_size = MAX_UPLOAD_BYTES + 1
MAX_FILES = 5
MAX_QUESTION_CHARS = 500
MAX_URL_CHARS = 2048
# 공고 문장 수 상한. 신호 묶기는 고유 문장 쌍마다 비교하므로 문장 수의 제곱으로 느려진다
# (실제 공고는 보통 100문장 이하). 50,000자 안에 짧은 줄 수천 개를 넣는 요청이 워커를 오래 잡지 못하게 한다.
MAX_SENTENCES = 300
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
    "one_of": "공고는 글, 링크, 파일 중 하나만 넣어 주세요.",
    "one_link": "공고 링크는 한 번에 하나만 넣어 주세요.",
    "empty": "공고 내용이 비어 있습니다.",
    "company_url": "회사 홈페이지 주소를 확인해 주세요. 예: https://example.com",
    "no_fetch": "이 서버에서는 링크 읽기가 꺼져 있습니다. 공고 내용을 복사해 붙여넣거나 PDF로 저장해 올려 주세요.",
    "fetch_fail": "이 링크는 열지 못했어요. 로그인이 필요하거나 자동 읽기를 막은 사이트일 수 있어요. 공고 내용을 복사해 붙여넣거나 PDF로 저장해 올려 주세요.",
    "fetch_reason": "이 주소는 가져올 수 없어요. 공고 텍스트를 붙여넣어 주세요.",
    "invalid": "입력 형식이 올바르지 않습니다.",
    "not_found": "찾을 수 없는 주소입니다.",
    "method": "허용되지 않는 요청 방식입니다.",
}


AI_READ_POSTING = "이미지(캡처·이미지 PDF)라 AI가 글자를 읽어 옮겼어요. 잘못 읽은 글자가 있을 수 있으니, 중요한 조건은 원본 공고에서 확인해 주세요."
AI_READ_MATERIALS = "{names}: 이미지(캡처·이미지 PDF)라 AI가 글자를 읽어 옮겼어요. 잘못 읽은 글자가 있을 수 있어요."
FELL_BACK = "기본 결과를 썼습니다"  # AI 단계가 빠졌을 때의 안내에 늘 들어가는 말 (enrich·pipeline)
SIMPLE_ANALYSIS = "지금은 일부를 간단 분석으로 보여 드려요. 잠시 뒤 다시 분석하면 더 자세히 볼 수 있어요."
SIMPLE_ANSWER = "지금은 공고에서 찾은 문장으로 간단히 답해 드려요."


@dataclass
class MaterialItem:
    """내 자료 하나: 붙여넣은 글 또는 올린 파일에서 꺼낸 글."""

    kind: str  # text | file
    name: str
    body: str
    note: str | None = None
    read_by: str = "code"


NDJSON = "application/x-ndjson"
STREAM_PING_S = 15.0
Emit = Callable[[dict], None]


def _silent(event: dict) -> None:
    return None


class ClientGone(Exception):
    """진행 상황을 보던 사용자가 떠났다: 분석을 멈춘다."""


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
    company_url: str | None = Field(default=None, max_length=300)


class ChatRequest(BaseModel):
    posting: Posting
    question: str


class ReportMdRequest(BaseModel):
    report: Report


# ---------------------------------------------------------------- 도우미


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


MAX_MATERIAL_URLS = 3
MIN_MATERIAL_URL_CHARS = 200  # 이보다 짧으면 로그인·자바스크립트 화면으로 보고 '읽지 못함'
MAX_MATERIAL_URL_CHARS = 20_000  # 링크 하나에서 쓰는 최대 글자 (자료 전체 한도와 AI 비용을 지키려고)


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
    # 회사 알아보기·동향이 여는 페이지: 큰 블로그와 새 글 목록(RSS)도 읽는다 (A51)
    fetch: Fetcher = fetcher or (lambda u: fetch_url(u, browse=True))
    # 사용자가 준 링크(공고 1건, 내 자료)는 PDF 파일이어도 읽는다. 회사 정보·동향 페이지는 PDF를 읽지 않는다.
    user_fetch: Fetcher = fetcher or (lambda u: fetch_url(u, allow_pdf=True))
    if provider_factory is None:
        def provider_factory(s: Settings) -> Any:  # noqa: E306
            return make_provider(s, fetcher=fetch)
    make: ProviderFactory = provider_factory
    trust_proxy = os.environ.get("JDLENS_TRUST_PROXY", "").strip().lower() in {"1", "true", "yes", "on"}
    limiter = SlidingWindowLimiter(settings.rate_limit_per_min, 60.0)
    chat_limiter = SlidingWindowLimiter(settings.rate_limit_per_min * CHAT_RATE_MULTIPLIER, 60.0)
    company_cache = CompanyCache()  # 회사 사이트와 블로그 글 목록 (A51)
    news_cache = NewsCache()  # 회사 동향 기사: 같은 회사면 하루 동안 다시 쓴다 (A48)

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
                        msg = f"올린 파일이 너무 큽니다(합계 {MAX_UPLOAD_BYTES // (1024 * 1024)}MB까지). 내용을 복사해 붙여넣어 주세요."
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
        else:
            h["Cache-Control"] = "no-cache"  # 쓸 때마다 바뀌었는지 묻는다 (새 화면에 옛 스크립트가 섞이지 않게)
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
        except (ApiError, ClientGone):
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

    def _plain_notices(notices: list[str], instead: str | None) -> list[str]:
        """AI 단계가 빠졌다는 기술적인 안내를 쉬운 한 줄로 바꾼다 (A45). 개발 모드에서는 그대로 보인다."""
        if settings.dev_mode:
            return notices
        kept = [n for n in notices if FELL_BACK not in n]
        return [instead, *kept] if instead and len(kept) < len(notices) else kept

    def _transcribe(data: bytes) -> tuple[FileText, Usage]:
        """이미지로 된 PDF를 AI로 읽는다 (A44). 상한은 분석 1회 상한을 조각 수로 나눠 쓴다."""
        return transcribe_pdf(data, lambda n: make(settings.model_copy(update={
            "model": settings.ocr_model, "max_cost_usd": settings.max_cost_usd / n})), settings.max_input_chars)

    def _trimmer() -> Any:
        """붙여넣은 페이지에서 공고 본문을 고르는 가벼운 모델 (A34). 기본 모드면 None."""
        try:
            return make(settings.model_copy(update={"model": settings.trim_model}))
        except Exception:  # noqa: BLE001 — 정제 공급자를 못 만들면 규칙으로만 자른다
            return None

    def _posting_from(
        url: str | None, text: str | None, file: tuple[str, FileText] | None = None,
    ) -> tuple[Posting, list[str]]:
        """(공고, 안내). 글·링크·파일 가운데 하나를 받아 모두 같은 정제(A34)를 거친다 (A41).

        글 칸에 링크만 들어오면 링크로 읽는다. 원문은 저장·기록하지 않는다.
        """
        from jdlens import pipeline

        url, text = _clean(url), _clean(text)
        if sum(x is not None for x in (url, text, file)) != 1:
            raise ApiError(400, MSG["one_of"], field="posting")
        if text is not None:
            links = links_only(text)
            if len(links) > 1:
                raise ApiError(400, MSG["one_link"], field="posting")
            if links:
                url, text = links[0], None
        if url is not None:
            posting, notices = _posting_from_url(url)
        elif file is not None:
            name, got = file
            _check_len(got.text, f"{name}의 글")
            posting, notices = pipeline.intake_paste(
                got.text, provider_factory=_trimmer, origin="file", title=got.title)
            if got.note:
                notices.append(f"{name}: {got.note}.")
            if got.read_by == "ai":
                notices.append(AI_READ_POSTING)
        else:
            assert text is not None
            _check_len(text, "공고 텍스트")
            posting, notices = pipeline.intake_paste(text, provider_factory=_trimmer)
        if not posting.sentences:
            raise ApiError(422, MSG["empty"], need_text=url is not None, field="posting")
        _check_sentences(posting)
        return posting, notices

    def _fetch_posting(url: str) -> FetchResult:
        """본문이 따로 있는 채용 사이트면 본문 주소를 먼저 읽는다 (A59). 못 읽으면 받은 링크로 돌아간다."""
        body_url = posting_body_url(url)
        if body_url is None:
            return user_fetch(url)
        fr = user_fetch(body_url)
        if fr.error or not fr.text.strip():
            log.info("posting body fetch failed: %s", _fetch_error_kind(fr.error))
            return user_fetch(url)
        page = user_fetch(url)  # 본문 칸의 제목은 "채용공고 상세" 같은 일반 이름이다: 제목만 원래 페이지에서
        if not page.error and (page.title or "").strip():
            fr = fr.model_copy(update={"title": page.title})
        return fr

    def _posting_from_url(url: str) -> tuple[Posting, list[str]]:
        from jdlens import pipeline

        if len(url) > MAX_URL_CHARS:
            raise ApiError(400, "URL이 너무 깁니다.", field="posting")
        if not settings.allow_fetch:
            raise ApiError(400, MSG["no_fetch"], need_text=True, field="posting")
        fr = _fetch_posting(url)
        if fr.error or not fr.text.strip():
            # 자세한 사유(해석된 IP 등 내부 정보)는 응답에 싣지 않고 종류만 서버 로그에 남긴다.
            log.info("fetch failed: %s", _fetch_error_kind(fr.error))
            raise ApiError(422, MSG["fetch_fail"], need_text=True, reason=MSG["fetch_reason"], field="posting")
        posting, notices = pipeline.intake_paste(
            fr.text[: settings.max_input_chars], source_url=url if fr.url != url else (fr.final_url or url),
            provider_factory=_trimmer, origin="url", title=fr.title)
        if pipeline.page_lacks_posting(posting, notices):
            # 메뉴·요약 칸만 읽혔다: 엉뚱한 글로 분석(과 AI 비용)을 시작하지 않고 다른 방법을 안내한다.
            raise ApiError(422, pipeline.NO_BODY_HINT_URL, need_text=True, field="posting")
        posting.fetched_at = fr.fetched_at
        return posting, notices

    def _read_material_urls(text: str, labeled: bool = False) -> tuple[str, list[MaterialSource]]:
        """자료 안의 '링크만 있는 줄'을 읽어 본문으로 바꾼다. 못 읽은 링크는 줄을 빼고 이유를 남긴다."""
        out: list[str] = []
        sources: list[MaterialSource] = []
        for line in text.split("\n"):
            url = material_link(line, labeled=labeled)
            if url is None:
                out.append(line)
                continue
            name = url[:300]
            if len(sources) >= MAX_MATERIAL_URLS:
                sources.append(MaterialSource(kind="url", name=name, status="failed",
                                              reason=f"링크는 {MAX_MATERIAL_URLS}개까지만 읽어요"))
                continue
            if not settings.allow_fetch:
                sources.append(MaterialSource(kind="url", name=name, status="failed",
                                              reason="이 서버는 링크 읽기가 꺼져 있어요"))
                continue
            fr = user_fetch(url)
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

    def _prepare_materials(items: list[MaterialItem]) -> tuple[str | None, list[MaterialSource], list[str]]:
        """링크를 읽고, 무엇을 얼마나 읽었는지 함께 돌려준다. 합계가 글자 상한을 넘으면 뒤쪽 자료부터 줄인다."""
        sources: list[MaterialSource] = []
        bodies: list[tuple[str, str]] = []
        room = settings.max_input_chars
        for item in items:
            labeled = item.kind == "text"
            expanded, url_sources = _read_material_urls(item.body, labeled=labeled)
            plain_lines = [ln for ln in item.body.split("\n")
                           if ln.strip() and material_link(ln, labeled=labeled) is None]
            own: list[MaterialSource] = []
            # 링크만 붙여넣었으면 '붙여넣은 글' 항목은 따로 세지 않는다.
            if plain_lines or not url_sources:
                plain = sum(len(ln) for ln in plain_lines)
                own.append(MaterialSource(
                    kind=item.kind, name=item.name[:300], status="read" if plain else "failed",  # type: ignore[arg-type]
                    chars=plain, reason=item.note if plain else "읽을 글이 없어요",
                    read_by=item.read_by))  # type: ignore[arg-type]
            own.extend(url_sources)
            sources.extend(own)
            rest = expanded.strip()
            if not rest:
                continue
            overhead = len(item.name) + 12  # join_materials의 "[자료: 이름]" 줄
            left = max(0, room - overhead) if len(items) > 1 or item.kind != "text" else room
            if len(rest) > left:
                rest = rest[:left].rstrip()
                for s in own:
                    if s.status == "read":
                        s.reason = f"자료가 길어 합계 {settings.max_input_chars:,}자까지만 썼어요"
            room -= len(rest) + overhead
            if rest:
                bodies.append((item.name, rest))
        if not bodies:
            text = None
        elif len(bodies) == 1 and len(items) == 1 and items[0].kind == "text":
            text = bodies[0][1]
        else:
            text = join_materials(bodies)
        notices = [
            f"포트폴리오 링크를 읽지 못했어요: {_host(s.name)} ({s.reason}). 내용을 복사해 붙여넣거나 PDF로 올려 주세요."
            for s in sources if s.kind == "url" and s.status == "failed"
        ]
        return text, sources, notices

    def _run_analyze(request: Request, posting: Posting, materials: str | None, req: AnalyzeRequest,
                     items: list[MaterialItem] | None = None,
                     intake_notices: list[str] | None = None, reading: list[Usage] | None = None,
                     emit: Emit = _silent) -> dict:
        from jdlens import pipeline  # 지연 import: 파이프라인 모듈 교체·테스트가 쉽도록

        if items is None:
            items = [MaterialItem("text", "붙여넣은 글", materials or "")] if _clean(materials) else []
        materials, sources, url_notices = _prepare_materials(items)
        _check_len(materials, "내 자료")
        options = AnalyzeOptions(
            want_proposals=req.want_proposals,
            want_trends=req.want_trends,
            company=_clean(req.company),
            company_url=normalize_site(req.company_url) if req.want_trends else None,
        )
        provider = make(settings)
        web = provider if (provider is not None and req.want_trends and isinstance(provider, WebTools)) else None
        request.state.mode = "ai" if provider is not None else "basic"
        read_notices = [AI_READ_MATERIALS.format(names=", ".join(s.name for s in sources if s.read_by == "ai"))] \
            if any(s.read_by == "ai" for s in sources) else []
        before = _plain_notices(intake_notices or [], None) + url_notices + read_notices

        def progress(step: str, state: str, partial: Report | None = None) -> None:
            emit({"event": "step", "step": step, "state": state})
            if partial is not None:
                partial.material_sources = sources
                partial.notices = before
                emit({"event": "report", "report": partial.model_dump(mode="json")})

        report = _guarded(lambda: pipeline.analyze(
            posting, _clean(materials), options, provider=provider, web=web, progress=progress, news_cache=news_cache,
            company_cache=company_cache))
        report.material_sources = sources
        for u in reading or []:  # 이미지로 된 PDF를 읽은 비용도 이 분석의 사용량이다
            for name in ("llm_calls", "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "cost_usd"):
                setattr(report.usage, name, getattr(report.usage, name) + getattr(u, name))
        report.notices = before + _plain_notices(report.notices, SIMPLE_ANALYSIS)
        return report.model_dump(mode="json")

    # ---------------- 경로

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok", "mode": _mode_available(), "version": VERSION, "dev": settings.dev_mode}

    def _plan(req: AnalyzeRequest, *, link: bool, posting_file: bool, files: bool, materials: bool) -> list[dict]:
        """이번 요청이 실제로 밟을 단계 (화면의 진행 목록, A46). 함께 도는 단계에는 같은 group을 적는다 (A49)."""
        ai = settings.ai_enabled
        together: list[tuple[str, str, str]] = []  # (단계, 묶음 제목에 쓸 이름, 항목 글)
        steps = [("files", "올린 파일에서 글자를 꺼내는 중")] if posting_file or files else []
        steps.append(("posting", "공고 페이지를 여는 중" if link else "공고를 문장으로 나누는 중"))
        steps.append(("rules", "같은 직무 공고에 흔한 요건을 걸러 내는 중"))
        if ai:
            steps.append(("signals", "이 공고만의 신호와 가이드를 쓰는 중"))
            if materials:
                together.append(("materials", "내 자료", "신호마다 내 자료에서 근거 찾기"))
            if req.want_trends:
                together.append(("company", "회사 소식", "회사 사이트와 테크 블로그 읽기"))
                together.append(("trends", "회사 소식", "회사 최근 소식 찾아 읽기"))
            if materials:
                together.append(("rewrites", "이력서 문장", "이력서 문장 다듬기"))
        out = [{"id": k, "label": v} for k, v in steps]
        if together:
            group = "·".join(dict.fromkeys(name for _, name, _ in together)) + "을 함께 살피는 중"
            out.extend({"id": k, "label": v, "group": group} for k, _, v in together)
        if ai and req.want_proposals:
            out.append({"id": "proposals", "label": "포트폴리오 제안을 쓰는 중"})
        return out

    def _read_upload(name: str, data: bytes, field: str, spent: list[float], reading: list[Usage],
                     emit: Emit) -> FileText:
        """파일 하나를 읽는다. 못 읽으면 분석(과 AI 비용)을 시작하기 전에 어느 파일인지 알린다."""
        left = PDF_TIME_BUDGET_S - spent[0]  # 요청 안 모든 파일이 함께 쓰는 시간 (AI가 읽는 시간은 따로 제한된다)
        if left <= 0:
            raise ApiError(413, "파일을 읽는 데 시간이 너무 오래 걸립니다. 내용을 복사해 붙여넣어 주세요.", field=field, file=name)
        got: FileText | None = None
        t0 = time.monotonic()
        try:
            try:
                got = read_file(name, data, settings.max_input_chars, time_budget_s=left)
            except NoTextError:
                if not settings.ai_enabled:
                    raise
            finally:
                spent[0] += time.monotonic() - t0
            if got is None or (got.image_based and settings.ai_enabled):
                image = extension(name) in IMAGE_EXTS
                kind = "캡처 이미지" if image else "이미지로 된 PDF"
                emit({"event": "note", "step": "files", "text": f"{name}: {kind}라 AI가 글자를 읽는 중 (10초 넘게 걸릴 수 있어요)"})
                try:
                    got, used = _transcribe(image_to_pdf(data) if image else data)
                    reading.append(used)
                except FileReadError:
                    if got is None:  # 글자가 조금이라도 있으면 그것으로 계속한다
                        raise
        except FileReadError as e:
            raise ApiError(e.status, f"{name}: {e.message}", field=field, file=name) from None
        return got

    def _job(request: Request, req: AnalyzeRequest, pasted: str | None, posting_file: tuple[str, bytes] | None,
             files: list[tuple[str, bytes]]) -> Callable[[Emit], dict]:
        """요청 하나의 일 전체 (파일 읽기 → 공고 → 분석). 스레드에서 돈다."""

        def work(emit: Emit) -> dict:
            link = bool(_clean(req.url)) or bool(req.text and links_only(req.text))
            emit({"event": "plan", "steps": _plan(
                req, link=link, posting_file=posting_file is not None, files=bool(files), materials=bool(pasted or files))})
            spent, reading = [0.0], []
            items = [MaterialItem("text", "붙여넣은 글", pasted)] if pasted else []
            got = None
            if posting_file is not None or files:
                emit({"event": "step", "step": "files", "state": "start"})
                if posting_file is not None:
                    got = posting_file[0], _read_upload(*posting_file, "posting", spent, reading, emit)
                for name, data in files:
                    text = _read_upload(name, data, "materials", spent, reading, emit)
                    items.append(MaterialItem("file", name, text.text, text.note, text.read_by))
                emit({"event": "step", "step": "files", "state": "done"})
            emit({"event": "step", "step": "posting", "state": "start"})
            posting, intake_notices = _posting_from(req.url, req.text, got)
            emit({"event": "step", "step": "posting", "state": "done"})
            return _run_analyze(request, posting, None, req, items, intake_notices, reading, emit)

        return work

    def _check_company_url(req: AnalyzeRequest) -> None:
        try:
            normalize_site(req.company_url)
        except ValueError:
            raise ApiError(400, MSG["company_url"]) from None

    async def _respond(request: Request, work: Callable[[Emit], dict]) -> Response:
        """Accept가 application/x-ndjson이면 진행 상황과 중간 리포트를 한 줄에 하나씩 흘려 보낸다 (A46).
        아니면 다 끝난 리포트 하나를 JSON으로 돌려준다."""
        if NDJSON not in request.headers.get("accept", ""):
            return JSONResponse(await run_in_threadpool(work, _silent))
        loop = asyncio.get_running_loop()
        events: asyncio.Queue[dict | None] = asyncio.Queue()
        gone = threading.Event()
        t0 = time.perf_counter()

        def push(event: dict | None) -> None:
            try:
                loop.call_soon_threadsafe(events.put_nowait, event)
            except RuntimeError:  # 서버가 내려가는 중
                gone.set()

        def emit(event: dict) -> None:
            if gone.is_set():  # 보는 사람이 떠났다: 다음 AI 단계(비용)를 시작하지 않는다
                raise ClientGone
            push(event)

        def run() -> None:
            outcome = "ok"
            try:
                push({"event": "done", "report": work(emit)})
            except ClientGone:
                outcome = "client gone"
            except ApiError as e:
                outcome = str(e.status)
                push({"event": "error", "status": e.status, "body": {"error": e.message, **e.extra}})
            except Exception as e:  # noqa: BLE001 — 내용은 남기지 않는다
                outcome = type(e).__name__
                log.error("internal %s", outcome)
                push({"event": "error", "status": 500, "body": {"error": MSG["server"]}})
            finally:
                log.info("analyze stream %s %.0fms mode=%s", outcome, (time.perf_counter() - t0) * 1000,
                         getattr(request.state, "mode", "-"))
                push(None)

        async def lines() -> AsyncIterator[str]:
            threading.Thread(target=run, daemon=True).start()
            try:
                while True:
                    try:
                        event = await asyncio.wait_for(events.get(), STREAM_PING_S)
                    except asyncio.TimeoutError:
                        yield "\n"  # 중간 프록시가 조용한 연결을 끊지 않게
                        continue
                    if event is None:
                        return
                    yield json.dumps(event, ensure_ascii=False) + "\n"
            finally:
                gone.set()

        return StreamingResponse(lines(), media_type=NDJSON, headers={"X-Accel-Buffering": "no"})

    @app.post("/api/analyze")
    async def analyze(req: AnalyzeRequest, request: Request) -> Response:
        _check_len(req.materials, "내 자료")
        _check_company_url(req)
        return await _respond(request, _job(request, req, _clean(req.materials), None, []))

    @app.post("/api/analyze/upload")
    async def analyze_upload(
        request: Request,
        url: str | None = Form(default=None),
        text: str | None = Form(default=None),
        materials: str | None = Form(default=None),
        want_proposals: bool = Form(default=True),
        want_trends: bool = Form(default=False),
        company: str | None = Form(default=None, max_length=100),
        company_url: str | None = Form(default=None, max_length=300),
        posting_file: UploadFile | None = File(default=None),
        files: list[UploadFile] | None = File(default=None),
    ) -> Response:
        files = [f for f in (files or []) if f.filename]
        if len(files) > MAX_FILES:
            raise ApiError(400, f"파일은 {MAX_FILES}개까지 올릴 수 있습니다.", field="materials")
        pasted = _clean(materials)
        _check_len(pasted, "내 자료")
        # 응답을 흘려 보내는 동안에는 올린 파일이 이미 닫혀 있다: 지금 메모리로 읽어 둔다
        posting_data = (_safe_name(posting_file.filename), await posting_file.read()) \
            if posting_file is not None and posting_file.filename else None
        data = [(_safe_name(f.filename), await f.read()) for f in files]
        req = AnalyzeRequest(url=url, text=text, want_proposals=want_proposals, want_trends=want_trends, company=company,
                             company_url=company_url)
        _check_company_url(req)
        return await _respond(request, _job(request, req, pasted, posting_data, data))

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
        ans.notices = _plain_notices(ans.notices, SIMPLE_ANSWER)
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
    def index() -> Response:
        # 화면 코드 주소에 내용 해시를 붙인다: 브라우저가 전에 받아 둔 app.js·style.css를 새 화면에 쓰지 않는다.
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        for name in ("app.js", "style.css"):
            digest = hashlib.sha256((STATIC_DIR / name).read_bytes()).hexdigest()[:12]
            html = html.replace(f'"/static/{name}"', f'"/static/{name}?v={digest}"')
        return Response(html, media_type="text/html; charset=utf-8")

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


logging.basicConfig(level=os.environ.get("JDLENS_LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s %(message)s")
app = create_app()
