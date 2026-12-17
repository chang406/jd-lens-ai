"""LLM 공급자 인터페이스와 구현 (PRD §7 AI 층, F11 비용 상한).

- `LLMProvider`: JSON 하나를 돌려주는 호출 계약. 근거는 ID로만 (DECISION A2).
- `WebTools`: 동향(F7)용 웹 검색 + 페이지 열기.
- `NullProvider`: 기본 모드. 호출하면 안 된다.
- `ReplayProvider` / `ReplayWebTools`: 테스트용 고정 응답. 네트워크·키 없이 돈다.
- `AnthropicProvider`: 실제 구현. 테스트에서는 가짜 client를 주입해서만 만든다.
- `CostMeter`: 호출 **전에** 보수적으로 비용을 추정해 상한을 넘으면 `BudgetExceeded`.
"""
from __future__ import annotations

import base64
import copy
import json
import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from jdlens import trace
from jdlens.config import Settings
from jdlens.models import Usage

# ---------------------------------------------------------------- 가격

# USD per 1M tokens: (input, output, cache_read). check current pricing —
# 가격은 바뀐다. 배포 전 https://platform.claude.com/docs 의 가격표와 맞춰 볼 것.
# (2026-11 기준 1st-party 단가. 모르는 모델은 아래 _price()가 가장 비싼 단가로 계산한다.)
PRICES: dict[str, tuple[float, float, float]] = {
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
    "claude-opus-5-5": (4.00, 20.00, 0.20),
}
CACHE_WRITE_MULTIPLIER = 1.25  # 5분 캐시 쓰기 = 입력 단가 × 1.25 (2026-12-16 가격표 확인)
WEB_SEARCH_USD = 0.01  # 검색 1회 = $10 / 1,000회 (2026-12-16 가격표 확인)
CHARS_PER_TOKEN = 2  # 한국어 보수 추정: 2글자 ≈ 1토큰

# 검색 결과가 다음 요청 입력에 주입되는 토큰의 보수 추정 (web_search 사전 예산 검사용).
# 실측 1회 16,000~17,500 토큰 (2026-12-16, A48).
WEB_RESULT_INPUT_TOKENS = 20_000

# 동향의 검색어·기사 고르기(A48)와 회사 사이트·블로그 글 고르기(A51)는 값싼 모델(settings.news_model)로 돈다. 사실 요약은 기본 모델.
NEWS_MODEL_TASKS = frozenset({"trends_queries", "trends_pick", "company_pick", "company_posts"})

# 서버 측 웹 검색 도구 타입 (한 곳에서만 바꾼다).
# 동향(F7)은 "검색 결과 URL 목록"만 필요하다. 동적 필터링판(web_search_20260209 이후)은 코드 실행으로
# 결과를 걸러 code_execution 결과 블록으로 돌려줄 수 있어 목록 파싱이 불안정하므로, 결과를
# web_search_tool_result 블록으로 그대로 주는 기본판을 쓴다 (모든 플랫폼에서 사용 가능).
WEB_SEARCH_TOOL_TYPE = "web_search_20250305"
SUBMIT_TOOL_NAME = "submit_result"
# PDF 조각 하나의 입력 토큰 보수 추정: 쪽 이미지 최대 1,568 + 글자 최대 3,000 (PDF support 문서, 2026-12 확인)
PDF_INPUT_TOKENS = 5000
# 검색 지역 (A58): 국내 기사·회사 페이지가 먼저 나오게 한다. 나라는 ISO 3166-1 두 글자.
SEARCH_LOCATION: dict[str, str] = {"type": "approximate", "country": "KR", "timezone": "Asia/Seoul"}
MAX_PAUSE_CONTINUATIONS = 2  # web_search의 pause_turn 재요청 상한


class BudgetExceeded(RuntimeError):
    """남은 예산으로 다음 호출의 보수적 추정 비용을 감당할 수 없다."""


class ProviderError(RuntimeError):
    """공급자 응답을 쓸 수 없다 (도구 호출 없음, 거절, 형식 오류 등)."""


def _price(model: str) -> tuple[float, float, float]:
    if model in PRICES:
        return PRICES[model]
    # 모르는 모델은 가장 비싼 단가로 (상한 판단이 느슨해지지 않도록)
    return max(PRICES.values(), key=lambda p: p[1])


class DailySpend:
    """프로세스 전체의 하루(UTC) 지출 누계. 스레드 안전. UTC 자정에 0으로 돌아간다.

    호출 전 `reserve(추정)`로 자리를 잡고, 호출 뒤 `settle(추정, 실제)`로 실제 비용으로 바꾼다.
    동시 요청이 함께 상한을 넘지 못하게 하기 위해서다. 호출이 예외로 끝나 settle되지 않은
    예약은 그대로 남는다 (지출을 많게 세는 쪽이 안전하다).
    """

    def __init__(self, clock: Callable[[], date] | None = None) -> None:
        self._lock = threading.Lock()
        self._clock = clock or (lambda: datetime.now(timezone.utc).date())
        self._day: date | None = None
        self._spent = 0.0

    def _roll(self) -> None:
        today = self._clock()
        if today != self._day:
            self._day, self._spent = today, 0.0

    @property
    def spent(self) -> float:
        with self._lock:
            self._roll()
            return self._spent

    def reserve(self, est_usd: float, cap_usd: float) -> date | None:
        """est를 더해도 cap 이하면 예약하고 예약한 날(UTC)을 돌려준다. 넘으면 None (아무것도 안 바꿈)."""
        with self._lock:
            self._roll()
            if self._spent + est_usd > cap_usd + 1e-12:
                return None
            self._spent += est_usd
            return self._day

    def settle(self, reserved_usd: float, reserved_day: date | None, actual_usd: float) -> None:
        """예약을 실제 비용으로 바꾼다. 그사이 자정을 넘겼으면 예약은 이미 사라졌으므로 실제만 더한다."""
        with self._lock:
            self._roll()
            if reserved_day == self._day:
                self._spent = max(0.0, self._spent - reserved_usd)
            self._spent += actual_usd

    def reset(self) -> None:
        with self._lock:
            self._day, self._spent = None, 0.0


DAILY_SPEND = DailySpend()  # AnthropicProvider가 기본으로 쓰는 프로세스 전역 누계


class CostMeter:
    """토큰을 누적하고 USD로 환산한다. `usage`(models.Usage)를 직접 갱신한다.

    daily·daily_cap_usd가 있으면 프로세스 전체 하루 지출 상한도 함께 본다 (F11).
    여러 스레드가 한 계산기를 함께 쓸 수 있다 (A46): check~record 사이의 추정 비용을 스레드마다 잡아 두고,
    다른 스레드가 쓰는 중인 몫까지 뺀 나머지로 실행당 상한을 본다.
    """

    def __init__(
        self,
        model: str,
        budget_usd: float,
        usage: Usage | None = None,
        *,
        daily: DailySpend | None = None,
        daily_cap_usd: float | None = None,
    ) -> None:
        self.model = model
        self.usage = usage if usage is not None else Usage()
        self.usage.budget_usd = budget_usd
        self.daily = daily
        self.daily_cap_usd = daily_cap_usd
        self._lock = threading.Lock()
        self._inflight: dict[int, tuple[float, date | None]] = {}  # 스레드 → (추정 비용, 예약한 날)

    @property
    def remaining(self) -> float:
        return self.usage.budget_usd - self.usage.cost_usd

    def room(self) -> float:
        """지금 더 쓸 수 있는 돈: 실행당 상한과 하루 상한 가운데 적게 남은 쪽."""
        with self._lock:
            left = self.remaining - sum(e for e, _ in self._inflight.values())
        if self.daily is not None and self.daily_cap_usd is not None:
            left = min(left, self.daily_cap_usd - self.daily.spent)
        return left

    def cost_of(self, input_tokens: int, output_tokens: int, cache_read: int = 0, cache_write: int = 0,
                model: str | None = None) -> float:
        """model: 이 호출에 쓴 모델. 없으면 계산기의 기본 모델."""
        p_in, p_out, p_cache = _price(model or self.model)
        return (
            input_tokens * p_in
            + output_tokens * p_out
            + cache_read * p_cache
            + cache_write * p_in * CACHE_WRITE_MULTIPLIER
        ) / 1_000_000

    def estimate(self, chars: int, max_tokens: int, extra_usd: float = 0.0, extra_input_tokens: int = 0,
                 model: str | None = None) -> float:
        input_tokens = max(1, chars // CHARS_PER_TOKEN) + max(0, extra_input_tokens)
        return self.cost_of(input_tokens, max_tokens, model=model) + extra_usd

    def check(self, *, chars: int, max_tokens: int, extra_usd: float = 0.0, extra_input_tokens: int = 0,
              model: str | None = None) -> None:
        """호출 전에 부른다. 실행당 상한 또는 하루 상한을 넘으면 BudgetExceeded (usage.budget_exhausted=True).

        max_tokens는 **실제로 요청에 보낼 값**(생각 토큰 여유 포함)을 넘긴다.
        """
        est = self.estimate(chars, max_tokens, extra_usd, extra_input_tokens, model)
        me = threading.get_ident()
        with self._lock:
            # 지난 호출이 record 없이(예외로) 끝났다면 하루 누계의 예약은 남겨 둔다 (지출을 많게 세는 쪽이 안전)
            self._inflight.pop(me, None)
            left = self.remaining - sum(e for e, _ in self._inflight.values())
            if est > left + 1e-12:
                self.usage.budget_exhausted = True
                raise BudgetExceeded(f"비용 상한 초과 예상: 추정 ${est:.4f} > 남은 ${max(left, 0):.4f}")
            day: date | None = None
            if self.daily is not None and self.daily_cap_usd is not None:
                day = self.daily.reserve(est, self.daily_cap_usd)
                if day is None:
                    self.usage.budget_exhausted = True
                    raise BudgetExceeded(
                        f"하루 비용 상한(${self.daily_cap_usd:.2f}) 초과 예상: 오늘 누계 ${self.daily.spent:.4f}"
                    )
            self._inflight[me] = (est, day)

    def release(self) -> None:
        """이 스레드의 단계가 끝났다: 예외로 끝난 호출의 실행당 예약을 푼다."""
        with self._lock:
            self._inflight.pop(threading.get_ident(), None)

    def record(
        self,
        input_tokens: int,
        output_tokens: int,
        cache_read: int = 0,
        cache_write: int = 0,
        web_searches: int = 0,
        model: str | None = None,
    ) -> None:
        # 검색·페이지 '횟수'는 웹 도구 래퍼(pipeline._RecordingWeb)가 센다. 여기서는 비용만.
        cost = self.cost_of(input_tokens, output_tokens, cache_read, cache_write, model) + web_searches * WEB_SEARCH_USD
        with self._lock:
            u = self.usage
            u.llm_calls += 1
            u.input_tokens += input_tokens
            u.cache_write_tokens += cache_write
            u.output_tokens += output_tokens
            u.cache_read_tokens += cache_read
            u.cost_usd += cost
            reserved, day = self._inflight.pop(threading.get_ident(), (0.0, None))
            if self.daily is not None:
                self.daily.settle(reserved, day, cost)


# ---------------------------------------------------------------- 프로토콜


@runtime_checkable
class LLMProvider(Protocol):
    usage: Usage

    def complete_json(
        self, *, task: str, system: str, user: str, schema: dict, max_tokens: int = 2000, pdf: bytes | None = None
    ) -> dict:
        """pdf: 함께 보여 줄 한 쪽짜리 PDF (이미지로 된 자료 읽기, A44). 없으면 글만 보낸다."""
        ...


@runtime_checkable
class WebTools(Protocol):
    def web_search(self, query: str, domains: Sequence[str] | None = None) -> list[dict]:
        """[{title, url, page_age?, snippet?}]  (page_age: 날짜 문자열, snippet: 요약. 둘 다 없을 수 있다)
        domains: 이 사이트(하위 도메인 포함)에서만 찾는다. 없으면 전체 웹."""
        ...

    def fetch_page(self, url: str) -> dict:
        """{url, text, published_at: date | None} + 있으면 {title, description, links: [{url, label}], feed_url,
        entries: [{url, title, published_at}]} (회사 알아보기가 쓴다, A51)"""
        ...


# ---------------------------------------------------------------- Null


class NullProvider:
    """기본 모드. 호출자는 이 공급자로 complete_json을 부르면 안 된다."""

    def __init__(self) -> None:
        self.usage = Usage()

    def complete_json(self, *, task: str, system: str, user: str, schema: dict, max_tokens: int = 2000,
                      pdf: bytes | None = None) -> dict:
        raise NotImplementedError("기본 모드(NullProvider)에서는 LLM을 부르지 않습니다")


# ---------------------------------------------------------------- Replay


def _load_fixtures(fixtures: Mapping[str, Any] | str | Path) -> dict[str, Any]:
    if isinstance(fixtures, Mapping):
        return dict(fixtures)
    path = Path(fixtures)
    if path.is_dir():
        merged: dict[str, Any] = {}
        for f in sorted(path.glob("*.json")):
            merged.update(json.loads(f.read_text(encoding="utf-8")))
        return merged
    return json.loads(path.read_text(encoding="utf-8"))


class ReplayProvider:
    """기록된 응답을 task 이름으로 돌려준다.

    fixtures: {task: 응답 dict | [응답 dict, ...]} 또는 JSON 파일/디렉터리 경로.
    - 목록이면 호출 순서대로 하나씩 꺼낸다 (마지막 것을 넘어가면 KeyError).
    - 응답이 {"__error__": "..."} 이면 ProviderError를 던진다 (공급자 오류 흉내).
    - "_" 로 시작하는 키(예: "_comment", "_web")는 task로 쓰지 않는다.
    사용량: 입력 = (system+user 글자 수)/2 토큰, 출력 = 응답 JSON 글자 수/2 토큰 (또는 고정값).
    """

    def __init__(
        self,
        fixtures: Mapping[str, Any] | str | Path,
        *,
        model: str = "claude-sonnet-5-5",
        budget_usd: float = 0.10,
        fake_input_tokens: int | None = None,
        fake_output_tokens: int | None = None,
    ) -> None:
        data = _load_fixtures(fixtures)
        self._responses: dict[str, list[Any]] = {}
        for task, value in data.items():
            if task.startswith("_"):
                continue
            self._responses[task] = list(value) if isinstance(value, list) else [value]
        self._cursor: dict[str, int] = {}
        self.calls: list[dict[str, Any]] = []
        self.usage = Usage()
        self.meter = CostMeter(model, budget_usd, self.usage)
        self._fake_in = fake_input_tokens
        self._fake_out = fake_output_tokens

    def tasks_called(self) -> list[str]:
        return [c["task"] for c in self.calls]

    def complete_json(self, *, task: str, system: str, user: str, schema: dict, max_tokens: int = 2000,
                      pdf: bytes | None = None) -> dict:
        if task not in self._responses:
            raise KeyError(
                f"ReplayProvider: task {task!r}의 고정 응답이 없습니다. 있는 task: {sorted(self._responses)}"
            )
        self.meter.check(chars=len(system) + len(user), max_tokens=max_tokens,
                         extra_input_tokens=PDF_INPUT_TOKENS if pdf else 0)
        idx = self._cursor.get(task, 0)
        seq = self._responses[task]
        if idx >= len(seq):
            raise KeyError(f"ReplayProvider: task {task!r}의 고정 응답 {len(seq)}개를 모두 썼습니다 (호출 {idx + 1}번째)")
        self._cursor[task] = idx + 1
        resp = seq[idx]
        self.calls.append(
            {"task": task, "system": system, "user": user, "schema": schema, "max_tokens": max_tokens, "pdf": pdf}
        )
        out_text = json.dumps(resp, ensure_ascii=False)
        in_tok = self._fake_in if self._fake_in is not None else (len(system) + len(user)) // CHARS_PER_TOKEN
        out_tok = self._fake_out if self._fake_out is not None else min(max_tokens, len(out_text) // CHARS_PER_TOKEN)
        self.meter.record(in_tok, out_tok)
        if isinstance(resp, dict) and "__error__" in resp:
            raise ProviderError(str(resp["__error__"]))
        return json.loads(out_text)  # 깊은 복사


class ReplayWebTools:
    """동향 테스트용 웹 도구. search: {query: results} 또는 모든 검색에 같은 결과(list).
    pages: {url: {text, published_at}}. 없는 URL은 ProviderError."""

    def __init__(self, search: Mapping[str, list[dict]] | list[dict], pages: Mapping[str, dict]) -> None:
        self._search = search
        self._pages = dict(pages)
        self.searches: list[str] = []
        self.domains: list[tuple[str, ...] | None] = []
        self.fetched: list[str] = []

    @classmethod
    def from_fixture(cls, data: Mapping[str, Any] | str | Path) -> "ReplayWebTools":
        d = _load_fixtures(data)
        web = d.get("_web", d)
        return cls(web.get("search", []), web.get("pages", {}))

    def web_search(self, query: str, domains: Sequence[str] | None = None) -> list[dict]:
        self.searches.append(query)
        self.domains.append(tuple(domains) if domains else None)
        if isinstance(self._search, Mapping):
            return [dict(r) for r in self._search.get(query, [])]
        return [dict(r) for r in self._search]

    def fetch_page(self, url: str) -> dict:
        self.fetched.append(url)
        if url not in self._pages:
            raise ProviderError(f"페이지를 열 수 없음: {url}")
        page = dict(self._pages[url])
        page.setdefault("url", url)
        return page


# ---------------------------------------------------------------- Anthropic

# ---- 모델별 요청 규칙 (claude-api 문서 기준, 2026-11) ----
# 구조화 출력(output_config.format, JSON 스키마)을 지원하는 모델. 이 모델들은 "JSON 하나 돌려주기"를
# 도구 없이 구조화 출력으로 받는다 (문서 권장: 강제 도구 호출이 JSON 추출용일 때는 구조화 출력).
STRUCTURED_OUTPUT_MODELS = {
    "claude-fable-5", "claude-fable-5-1", "claude-fable-5-2",
    "claude-mythos-5", "claude-mythos-5-1", "claude-mythos-5-2",
    "claude-opus-5-5", "claude-opus-5", "claude-opus-4-8", "claude-opus-4-7", "claude-opus-4-6", "claude-opus-4-5",
    "claude-sonnet-5-5", "claude-sonnet-5", "claude-sonnet-4-6",
    "claude-haiku-5-5", "claude-haiku-4-5",
}
# 강제 tool_choice(any/tool)를 400으로 거절하는 모델 (문서 목록).
NO_FORCED_TOOL_CHOICE = {
    "claude-fable-5-1", "claude-fable-5-2", "claude-mythos-5-1", "claude-mythos-5-2",
    "claude-opus-5-5", "claude-sonnet-5-5",
}
# 강제 tool_choice를 받는다고 문서로 확인된 모델. 목록에 없는(모르는) 모델은 도구 경로에서 auto + 지시문.
FORCED_TOOL_CHOICE_OK = {
    "claude-fable-5", "claude-mythos-5", "claude-opus-5", "claude-opus-4-8", "claude-opus-4-7",
    "claude-opus-4-6", "claude-opus-4-5", "claude-sonnet-5", "claude-sonnet-4-6", "claude-sonnet-4-5",
    "claude-haiku-5-5", "claude-haiku-4-5",
}
# thinking·effort: 문서가 허용하는 모양만 보낸다.
# - sonnet-5-5: thinking을 끄려면 {"type": "between_tools"} (다른 필드 없이, effort high 이하에서만).
# - opus-5-5 / fable / mythos: thinking을 끌 수 없다 → thinking 인자를 보내지 않고 effort로 조절.
# - haiku-5-5 / sonnet-5 / opus-5: 생략하면 adaptive로 돈다 → effort만 낮춘다.
# - opus-4-8/4-7 등: 생략하면 thinking 없이 돈다.
MODEL_EXTRA_PARAMS: dict[str, dict[str, Any]] = {
    "claude-sonnet-5-5": {"thinking": {"type": "between_tools"}},
    "claude-opus-5-5": {"output_config": {"effort": "low"}},
    "claude-opus-5": {"output_config": {"effort": "low"}},
    "claude-haiku-5-5": {"output_config": {"effort": "low"}},
    "claude-sonnet-5": {"output_config": {"effort": "low"}},
    "claude-fable-5": {"output_config": {"effort": "low"}},
    "claude-fable-5-1": {"output_config": {"effort": "low"}},
    "claude-fable-5-2": {"output_config": {"effort": "low"}},
    "claude-mythos-5": {"output_config": {"effort": "low"}},
    "claude-mythos-5-1": {"output_config": {"effort": "low"}},
    "claude-mythos-5-2": {"output_config": {"effort": "low"}},
}
# thinking이 꺼진 채 도는 모델. 나머지(모르는 모델 포함)는 생각 토큰 여유를 max_tokens에 더한다.
THINKING_OFF_MODELS = {
    "claude-sonnet-5-5", "claude-opus-4-8", "claude-opus-4-7", "claude-opus-4-6", "claude-opus-4-5",
    "claude-sonnet-4-6", "claude-sonnet-4-5", "claude-haiku-4-5",
}
THINKING_HEADROOM_TOKENS = 2048  # effort=low에서의 생각 토큰 여유 (답 토큰과 별도)

_UNSUPPORTED_SCHEMA_KEYS = {
    "minLength", "maxLength", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf",
    "minItems", "maxItems", "uniqueItems", "default", "pattern",
}


def strict_json_schema(schema: dict) -> dict:
    """구조화 출력용 스키마: 모든 object에 additionalProperties=false, 모든 속성을 required로,
    지원하지 않는 제약(길이·개수·범위·기본값)은 뺀다. 빠진 제약은 enrich의 pydantic Draft가 다시 검사한다."""

    def walk(node: Any) -> Any:
        if isinstance(node, list):
            return [walk(x) for x in node]
        if not isinstance(node, dict):
            return node
        # "properties" 아래 키는 필드 이름이다: 제약 키워드와 이름이 같아도(예: 제안의 'minimum') 지우지 않는다 (A19)
        out = {
            k: ({name: walk(sub) for name, sub in v.items()} if k == "properties" and isinstance(v, dict) else walk(v))
            for k, v in node.items() if k not in _UNSUPPORTED_SCHEMA_KEYS
        }
        if out.get("type") == "object" or "properties" in out:
            props = out.get("properties") or {}
            out["properties"] = props
            out["required"] = list(props)
            out["additionalProperties"] = False
        return out

    return walk(copy.deepcopy(schema))


def _parse_json_text(text: str) -> Any:
    text = text.strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    start, end = text.find("{"), text.rfind("}")
    if 0 <= start < end:
        try:
            return json.loads(text[start : end + 1])
        except ValueError:
            pass
    raise ProviderError("응답 JSON을 읽을 수 없음")


Fetcher = Callable[[str], Any]


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _ms(t0: float | None) -> int:
    return int((time.perf_counter() - t0) * 1000) if t0 is not None else -1


def _to_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


class AnthropicProvider:
    """실제 Anthropic API 공급자. `client=`로 가짜 클라이언트를 주입할 수 있다 (테스트용).

    complete_json: 구조화 출력을 지원하는 모델은 output_config.format(JSON 스키마)으로, 나머지는 제출 도구
    하나로 JSON을 받는다. 시스템 프롬프트에는 cache_control(ephemeral)을 단다.
    비용: 실행당 상한(max_cost_usd) + 프로세스 전체 하루 상한(daily_max_cost_usd, UTC 자정 초기화).
    """

    def __init__(
        self,
        settings: Settings,
        *,
        client: Any = None,
        fetcher: Fetcher | None = None,
        daily: DailySpend | None = None,
    ) -> None:
        self.settings = settings
        self.model = settings.model
        self.usage = Usage()
        self.meter = CostMeter(
            self.model, settings.max_cost_usd, self.usage,
            daily=daily if daily is not None else DAILY_SPEND,
            daily_cap_usd=settings.daily_max_cost_usd,
        )
        self._fetcher = fetcher
        self.run_id = uuid.uuid4().hex[:8]  # 추적 로그에서 한 분석의 줄을 묶는다 (A58)
        if client is None:
            import anthropic  # 지연 import: 기본 모드에서는 불러오지 않는다

            if settings.anthropic_api_key:
                client = anthropic.Anthropic(api_key=settings.anthropic_api_key, timeout=60.0, max_retries=1)
            else:
                # 키가 없으면 SDK가 `ant auth login` 프로필(설정 폴더의 활성 프로필)에서 자격 증명을 찾는다
                client = anthropic.Anthropic(timeout=60.0, max_retries=1)
        self._client = client

    # -- 공통 --
    def _record(self, response: Any, model: str, task: str = "-", t0: float | None = None) -> None:
        u = _get(response, "usage")
        if u is None:
            self.meter.record(0, 0, model=model)
            return
        stu = _get(u, "server_tool_use")
        searches = int(_get(stu, "web_search_requests", 0) or 0) if stu is not None else 0
        inp = int(_get(u, "input_tokens", 0) or 0)
        out = int(_get(u, "output_tokens", 0) or 0)
        cache_read = int(_get(u, "cache_read_input_tokens", 0) or 0)
        cache_write = int(_get(u, "cache_creation_input_tokens", 0) or 0)
        self.meter.record(inp, out, cache_read=cache_read, cache_write=cache_write, web_searches=searches, model=model)
        usd = self.meter.cost_of(inp, out, cache_read, cache_write, model) + searches * WEB_SEARCH_USD
        trace.step(self.run_id, task, model=model, ms=_ms(t0), input=inp, output=out,
                   cache_read=cache_read, searches=searches, usd=round(usd, 6))

    def _base_params(self, max_tokens: int, model: str) -> dict[str, Any]:
        """model·max_tokens(답 + 생각 토큰 여유)·모델별 thinking/effort. 예산 검사는 이 max_tokens로 한다."""
        total = max_tokens + (0 if model in THINKING_OFF_MODELS else THINKING_HEADROOM_TOKENS)
        params: dict[str, Any] = {"model": model, "max_tokens": total}
        params.update(copy.deepcopy(MODEL_EXTRA_PARAMS.get(model, {})))
        return params

    # -- LLMProvider --
    def complete_json(self, *, task: str, system: str, user: str, schema: dict, max_tokens: int = 2000,
                      pdf: bytes | None = None) -> dict:
        model = self.settings.news_model if task in NEWS_MODEL_TASKS else self.model
        params = self._base_params(max_tokens, model)
        self.meter.check(chars=len(system) + len(user), max_tokens=params["max_tokens"],
                         extra_input_tokens=PDF_INPUT_TOKENS if pdf else 0, model=model)
        content: Any = user
        if pdf:
            content = [
                {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                "data": base64.standard_b64encode(pdf).decode("ascii")}},
                {"type": "text", "text": user},
            ]
        if model in STRUCTURED_OUTPUT_MODELS:
            return self._complete_structured(task, system, content, schema, params)
        return self._complete_with_tool(task, system, content, schema, params)

    def _complete_structured(self, task: str, system: str, user: Any, schema: dict, params: dict) -> dict:
        t0 = time.perf_counter()
        output_config = dict(params.pop("output_config", {}))
        output_config["format"] = {"type": "json_schema", "schema": strict_json_schema(schema)}
        response = self._client.messages.create(
            **params,
            output_config=output_config,
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": user}],
        )
        self._record(response, params["model"], task, t0)
        stop = _get(response, "stop_reason")
        if stop == "refusal":
            raise ProviderError(f"{task}: 모델이 요청을 거절했습니다")
        if stop == "max_tokens":
            raise ProviderError(f"{task}: max_tokens에 닿아 응답이 잘렸습니다")
        text = "".join(
            str(_get(b, "text", "") or "") for b in (_get(response, "content", []) or []) if _get(b, "type") == "text"
        )
        if not text.strip():
            raise ProviderError(f"{task}: 텍스트 응답이 없음 (stop_reason={stop})")
        data = _parse_json_text(text)
        if not isinstance(data, dict):
            raise ProviderError(f"{task}: 응답이 JSON 객체가 아님")
        return data

    def _complete_with_tool(self, task: str, system: str, user: Any, schema: dict, params: dict) -> dict:
        """구조화 출력을 지원한다고 확인되지 않은 모델: 제출 도구 하나로 받는다.
        강제 tool_choice는 받는다고 확인된 모델에만 쓰고, 나머지(모르는 모델 포함)는 auto + 지시문."""
        t0 = time.perf_counter()
        tool = {
            "name": SUBMIT_TOOL_NAME,
            "description": f"'{task}' 작업 결과를 JSON으로 제출한다. 답은 반드시 이 도구 호출 하나로만 낸다.",
            "input_schema": schema,
        }
        if params["model"] in FORCED_TOOL_CHOICE_OK and params["model"] not in NO_FORCED_TOOL_CHOICE:
            tool_choice: dict[str, Any] = {"type": "tool", "name": SUBMIT_TOOL_NAME}
        else:
            tool_choice = {"type": "auto"}
            system = system + f"\n\n반드시 `{SUBMIT_TOOL_NAME}` 도구를 한 번 호출해 결과를 제출하세요. 다른 글은 쓰지 마세요."
        response = self._client.messages.create(
            **params,
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": user}],
            tools=[tool],
            tool_choice=tool_choice,
        )
        self._record(response, params["model"], task, t0)
        stop = _get(response, "stop_reason")
        if stop == "refusal":
            raise ProviderError(f"{task}: 모델이 요청을 거절했습니다")
        for block in _get(response, "content", []) or []:
            if _get(block, "type") == "tool_use" and _get(block, "name") == SUBMIT_TOOL_NAME:
                data = _get(block, "input")
                if isinstance(data, str):
                    data = _parse_json_text(data)
                if not isinstance(data, dict):
                    raise ProviderError(f"{task}: 도구 입력이 객체가 아님")
                return data
        if stop == "max_tokens":
            raise ProviderError(f"{task}: max_tokens에 닿아 응답이 잘렸습니다")
        raise ProviderError(f"{task}: 도구 호출이 없는 응답 (stop_reason={stop})")

    # -- WebTools --
    @staticmethod
    def _search_results(response: Any) -> list[dict]:
        results: list[dict] = []
        for block in _get(response, "content", []) or []:
            if _get(block, "type") != "web_search_tool_result":
                continue
            content = _get(block, "content")
            if not isinstance(content, list):  # 오류 객체 (예: max_uses_exceeded)
                continue
            for item in content:
                url = _get(item, "url")
                if not url:
                    continue
                results.append({
                    "title": _get(item, "title", "") or "",
                    "url": url,
                    "page_age": _get(item, "page_age", "") or "",  # 검색 엔진이 본 페이지 나이(날짜 문자열)
                })
        return results

    def web_search(self, query: str, domains: Sequence[str] | None = None) -> list[dict]:
        try:
            return self._web_search(query, domains)
        finally:
            self.meter.release()  # 검색은 따로 만든 스레드에서 돈다: 실패한 검색의 예약이 남지 않게 (A46)

    def _web_search(self, query: str, domains: Sequence[str] | None) -> list[dict]:
        """웹 검색 1회 (값싼 모델, A48) → [{title, url, page_age}]. pause_turn이면 최대 MAX_PAUSE_CONTINUATIONS번 이어 받는다."""
        model = self.settings.news_model
        params = self._base_params(1024, model)
        tool: dict[str, Any] = {"type": WEB_SEARCH_TOOL_TYPE, "name": "web_search", "max_uses": 1,
                                "user_location": dict(SEARCH_LOCATION)}
        if domains:
            tool["allowed_domains"] = list(domains)
        tools = [tool]
        messages: list[dict[str, Any]] = [{
            "role": "user",
            "content": f"다음 검색어로 웹 검색을 한 번만 하세요. 요약은 필요 없습니다.\n검색어: {query}",
        }]
        chars = len(query) + 200
        self.meter.check(chars=chars, max_tokens=params["max_tokens"], extra_usd=WEB_SEARCH_USD,
                         extra_input_tokens=WEB_RESULT_INPUT_TOKENS, model=model)
        t0 = time.perf_counter()
        results, response = self._search_once(chars, WEB_RESULT_INPUT_TOKENS,
                                              **params, messages=list(messages), tools=tools)
        container_id = _get(_get(response, "container"), "id")
        for _ in range(MAX_PAUSE_CONTINUATIONS):
            if results or _get(response, "stop_reason") != "pause_turn":
                break
            # 문서: 응답을 그대로 assistant 메시지로 붙여 다시 보내면 서버가 이어서 한다 ("계속" 메시지 금지)
            messages.append({"role": "assistant", "content": _get(response, "content", []) or []})
            # 이어 받는 요청에는 이미 주입된 결과가 다시 입력으로 들어간다 → 결과 토큰을 한 번 더 잡는다
            self.meter.check(chars=chars, max_tokens=params["max_tokens"], extra_usd=WEB_SEARCH_USD,
                             extra_input_tokens=2 * WEB_RESULT_INPUT_TOKENS, model=model)
            extra: dict[str, Any] = {"container": container_id} if container_id else {}
            results, response = self._search_once(chars, 2 * WEB_RESULT_INPUT_TOKENS,
                                                  **params, messages=list(messages), tools=tools, **extra)
            container_id = _get(_get(response, "container"), "id") or container_id
        trace.step(self.run_id, "web_search", model=model, ms=_ms(t0), results=len(results),
                   scoped=bool(domains))
        return results

    def _search_once(self, chars: int, result_tokens: int, **request: Any) -> tuple[list[dict], Any]:
        """검색 요청 하나. 결과 목록이 도착하면 바로 끊는다 (A53): 그 뒤로 모델이 쓰는 생각과 요약은 쓰지 않는다.

        끊으면 마지막 사용량이 오지 않으므로, 호출 전에 잡은 보수적 추정값을 그대로 쓴 것으로 센다.
        결과 없이 끝났으면 (빈 목록, 전체 응답)을 돌려준다."""
        with self._client.messages.stream(**request) as stream:
            for event in stream:
                if _get(event, "type") != "content_block_start":
                    continue
                results = self._search_results({"content": [_get(event, "content_block")]})
                if results:
                    self.meter.record(chars // CHARS_PER_TOKEN + result_tokens, request["max_tokens"],
                                      web_searches=1, model=request["model"])
                    return results, None
            response = stream.get_final_message()
        self._record(response, request["model"], "web_search_empty")
        return [], response

    def fetch_page(self, url: str) -> dict:
        if not self.settings.allow_fetch:
            raise ProviderError("페이지 가져오기가 꺼져 있습니다 (JDLENS_ALLOW_FETCH=false)")
        if self._fetcher is None:
            raise ProviderError("fetch_page에 쓸 fetcher가 주입되지 않았습니다")
        result = self._fetcher(url)
        err = _get(result, "error")
        if err:
            raise ProviderError(f"페이지를 열 수 없음: {err}")
        text = _get(result, "text") or ""
        return {
            "url": url,  # 요청한 URL (LLM이 고른 URL과 V2 대조에 쓴다)
            "final_url": _get(result, "final_url") or _get(result, "url") or url,
            "text": text,
            "published_at": _to_date(_get(result, "published_at")),
            "title": _get(result, "title") or "",
            "links": [{"url": _get(x, "url"), "label": _get(x, "label", "")} for x in _get(result, "links") or []],
            "feed_url": _get(result, "feed_url"),
            "description": _get(result, "description") or "",
            "entries": [{"url": _get(x, "url"), "title": _get(x, "title", ""),
                         "published_at": _to_date(_get(x, "published_at"))} for x in _get(result, "entries") or []],
        }


def make_provider(settings: Settings, *, fetcher: Fetcher | None = None) -> AnthropicProvider | None:
    """키가 있거나 CLI 프로필 사용을 켰으면 AnthropicProvider, 아니면 None (기본 모드)."""
    if not settings.ai_enabled:
        return None
    return AnthropicProvider(settings, fetcher=fetcher)
