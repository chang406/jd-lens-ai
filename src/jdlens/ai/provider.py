"""LLM 공급자 인터페이스와 구현 (PRD §7 AI 층, F11 비용 상한).

- `LLMProvider`: JSON 하나를 돌려주는 호출 계약. 근거는 ID로만 (DECISION A2).
- `WebTools`: 동향(F7)용 웹 검색 + 페이지 열기.
- `NullProvider`: 기본 모드. 호출하면 안 된다.
- `ReplayProvider` / `ReplayWebTools`: 테스트용 고정 응답. 네트워크·키 없이 돈다.
- `AnthropicProvider`: 실제 구현. 테스트에서는 가짜 client를 주입해서만 만든다.
- `CostMeter`: 호출 **전에** 보수적으로 비용을 추정해 상한을 넘으면 `BudgetExceeded`.
"""
from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from datetime import date, datetime
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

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
CACHE_WRITE_MULTIPLIER = 1.25  # 5분 캐시 쓰기 = 입력 단가 × 1.25 (확인 필요)
WEB_SEARCH_USD = 0.01  # 검색 1회 = $10 / 1,000회 (확인 필요)
CHARS_PER_TOKEN = 2  # 한국어 보수 추정: 2글자 ≈ 1토큰

# 서버 측 웹 검색 도구 타입 (한 곳에서만 바꾼다).
WEB_SEARCH_TOOL_TYPE = "web_search_20260318"  # Claude 4.6 이후 모델용. 그 이전 모델·Vertex는 "web_search_20250305"
SUBMIT_TOOL_NAME = "submit_result"


class BudgetExceeded(RuntimeError):
    """남은 예산으로 다음 호출의 보수적 추정 비용을 감당할 수 없다."""


class ProviderError(RuntimeError):
    """공급자 응답을 쓸 수 없다 (도구 호출 없음, 거절, 형식 오류 등)."""


def _price(model: str) -> tuple[float, float, float]:
    if model in PRICES:
        return PRICES[model]
    # 모르는 모델은 가장 비싼 단가로 (상한 판단이 느슨해지지 않도록)
    return max(PRICES.values(), key=lambda p: p[1])


class CostMeter:
    """토큰을 누적하고 USD로 환산한다. `usage`(models.Usage)를 직접 갱신한다."""

    def __init__(self, model: str, budget_usd: float, usage: Usage | None = None) -> None:
        self.model = model
        self.usage = usage if usage is not None else Usage()
        self.usage.budget_usd = budget_usd

    @property
    def remaining(self) -> float:
        return self.usage.budget_usd - self.usage.cost_usd

    def cost_of(self, input_tokens: int, output_tokens: int, cache_read: int = 0, cache_write: int = 0) -> float:
        p_in, p_out, p_cache = _price(self.model)
        return (
            input_tokens * p_in
            + output_tokens * p_out
            + cache_read * p_cache
            + cache_write * p_in * CACHE_WRITE_MULTIPLIER
        ) / 1_000_000

    def estimate(self, chars: int, max_tokens: int, extra_usd: float = 0.0) -> float:
        input_tokens = max(1, chars // CHARS_PER_TOKEN)
        return self.cost_of(input_tokens, max_tokens) + extra_usd

    def check(self, *, chars: int, max_tokens: int, extra_usd: float = 0.0) -> None:
        """호출 전에 부른다. 감당 못 하면 BudgetExceeded (usage.budget_exhausted=True)."""
        est = self.estimate(chars, max_tokens, extra_usd)
        if est > self.remaining + 1e-12:
            self.usage.budget_exhausted = True
            raise BudgetExceeded(
                f"비용 상한 초과 예상: 추정 ${est:.4f} > 남은 ${max(self.remaining, 0):.4f}"
            )

    def record(
        self,
        input_tokens: int,
        output_tokens: int,
        cache_read: int = 0,
        cache_write: int = 0,
        web_searches: int = 0,
    ) -> None:
        u = self.usage
        u.llm_calls += 1
        u.input_tokens += input_tokens + cache_write
        u.output_tokens += output_tokens
        u.cache_read_tokens += cache_read
        u.web_searches += web_searches
        u.cost_usd += self.cost_of(input_tokens, output_tokens, cache_read, cache_write)
        u.cost_usd += web_searches * WEB_SEARCH_USD


# ---------------------------------------------------------------- 프로토콜


@runtime_checkable
class LLMProvider(Protocol):
    usage: Usage

    def complete_json(
        self, *, task: str, system: str, user: str, schema: dict, max_tokens: int = 2000
    ) -> dict: ...


@runtime_checkable
class WebTools(Protocol):
    def web_search(self, query: str) -> list[dict]:
        """[{title, url, snippet}]"""
        ...

    def fetch_page(self, url: str) -> dict:
        """{url, text, published_at: date | None}"""
        ...


# ---------------------------------------------------------------- Null


class NullProvider:
    """기본 모드. 호출자는 이 공급자로 complete_json을 부르면 안 된다."""

    def __init__(self) -> None:
        self.usage = Usage()

    def complete_json(self, *, task: str, system: str, user: str, schema: dict, max_tokens: int = 2000) -> dict:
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

    def complete_json(self, *, task: str, system: str, user: str, schema: dict, max_tokens: int = 2000) -> dict:
        if task not in self._responses:
            raise KeyError(
                f"ReplayProvider: task {task!r}의 고정 응답이 없습니다. 있는 task: {sorted(self._responses)}"
            )
        self.meter.check(chars=len(system) + len(user), max_tokens=max_tokens)
        idx = self._cursor.get(task, 0)
        seq = self._responses[task]
        if idx >= len(seq):
            raise KeyError(f"ReplayProvider: task {task!r}의 고정 응답 {len(seq)}개를 모두 썼습니다 (호출 {idx + 1}번째)")
        self._cursor[task] = idx + 1
        resp = seq[idx]
        self.calls.append(
            {"task": task, "system": system, "user": user, "schema": schema, "max_tokens": max_tokens}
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
        self.fetched: list[str] = []

    @classmethod
    def from_fixture(cls, data: Mapping[str, Any] | str | Path) -> "ReplayWebTools":
        d = _load_fixtures(data)
        web = d.get("_web", d)
        return cls(web.get("search", []), web.get("pages", {}))

    def web_search(self, query: str) -> list[dict]:
        self.searches.append(query)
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

# 강제 tool_choice({"type": "tool"})를 400으로 거절하는 모델. 이 모델들은 tool_choice=auto +
# 시스템 프롬프트 지시로 도구 호출을 유도한다 (응답에 도구 호출이 없으면 ProviderError).
NO_FORCED_TOOL_CHOICE = {"claude-sonnet-5-5", "claude-opus-5-5", "claude-fable-5-1", "claude-fable-5-2"}
# 모델별 추가 요청 인자. sonnet-5-5는 thinking을 끄려면 between_tools를 쓴다 (JSON 추출에 생각 토큰 불필요).
MODEL_EXTRA_PARAMS: dict[str, dict[str, Any]] = {
    "claude-sonnet-5-5": {"thinking": {"type": "between_tools"}},
}

Fetcher = Callable[[str], Any]


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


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

    complete_json: 도구 하나(input_schema = schema)를 정의하고 그 도구 호출의 input을 돌려준다.
    시스템 프롬프트에는 cache_control(ephemeral)을 단다.
    """

    def __init__(self, settings: Settings, *, client: Any = None, fetcher: Fetcher | None = None) -> None:
        self.settings = settings
        self.model = settings.model
        self.usage = Usage()
        self.meter = CostMeter(self.model, settings.max_cost_usd, self.usage)
        self._fetcher = fetcher
        if client is None:
            import anthropic  # 지연 import: 기본 모드에서는 불러오지 않는다

            client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
        self._client = client

    # -- 공통 --
    def _record(self, response: Any) -> None:
        u = _get(response, "usage")
        if u is None:
            self.meter.record(0, 0)
            return
        stu = _get(u, "server_tool_use")
        searches = int(_get(stu, "web_search_requests", 0) or 0) if stu is not None else 0
        self.meter.record(
            int(_get(u, "input_tokens", 0) or 0),
            int(_get(u, "output_tokens", 0) or 0),
            cache_read=int(_get(u, "cache_read_input_tokens", 0) or 0),
            cache_write=int(_get(u, "cache_creation_input_tokens", 0) or 0),
            web_searches=searches,
        )

    def _base_params(self, max_tokens: int) -> dict[str, Any]:
        params: dict[str, Any] = {"model": self.model, "max_tokens": max_tokens}
        params.update(MODEL_EXTRA_PARAMS.get(self.model, {}))
        return params

    # -- LLMProvider --
    def complete_json(self, *, task: str, system: str, user: str, schema: dict, max_tokens: int = 2000) -> dict:
        self.meter.check(chars=len(system) + len(user), max_tokens=max_tokens)
        tool = {
            "name": SUBMIT_TOOL_NAME,
            "description": f"'{task}' 작업 결과를 JSON으로 제출한다. 답은 반드시 이 도구 호출 하나로만 낸다.",
            "input_schema": schema,
        }
        if self.model in NO_FORCED_TOOL_CHOICE:
            tool_choice: dict[str, Any] = {"type": "auto"}
            system = system + f"\n\n반드시 `{SUBMIT_TOOL_NAME}` 도구를 한 번 호출해 결과를 제출하세요. 다른 글은 쓰지 마세요."
        else:
            tool_choice = {"type": "tool", "name": SUBMIT_TOOL_NAME}
        response = self._client.messages.create(
            **self._base_params(max_tokens),
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": user}],
            tools=[tool],
            tool_choice=tool_choice,
        )
        self._record(response)
        stop = _get(response, "stop_reason")
        if stop == "refusal":
            raise ProviderError(f"{task}: 모델이 요청을 거절했습니다")
        for block in _get(response, "content", []) or []:
            if _get(block, "type") == "tool_use" and _get(block, "name") == SUBMIT_TOOL_NAME:
                data = _get(block, "input")
                if isinstance(data, str):
                    data = json.loads(data)
                if not isinstance(data, dict):
                    raise ProviderError(f"{task}: 도구 입력이 객체가 아님")
                return data
        if stop == "max_tokens":
            raise ProviderError(f"{task}: max_tokens에 닿아 응답이 잘렸습니다")
        raise ProviderError(f"{task}: 도구 호출이 없는 응답 (stop_reason={stop})")

    # -- WebTools --
    def web_search(self, query: str) -> list[dict]:
        max_tokens = 1024
        self.meter.check(chars=len(query) + 200, max_tokens=max_tokens, extra_usd=WEB_SEARCH_USD)
        response = self._client.messages.create(
            **self._base_params(max_tokens),
            messages=[{"role": "user", "content": f"다음 검색어로 웹 검색을 한 번만 하세요. 요약은 필요 없습니다.\n검색어: {query}"}],
            tools=[{"type": WEB_SEARCH_TOOL_TYPE, "name": "web_search", "max_uses": 1}],
        )
        self._record(response)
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
                results.append(
                    {
                        "title": _get(item, "title", "") or "",
                        "url": url,
                        "snippet": _get(item, "page_age", "") or "",
                    }
                )
        return results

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
        self.usage.pages_fetched += 1
        return {
            "url": url,  # 요청한 URL (LLM이 고른 URL과 V2 대조에 쓴다)
            "final_url": _get(result, "final_url") or _get(result, "url") or url,
            "text": text,
            "published_at": _to_date(_get(result, "published_at")),
        }


def make_provider(settings: Settings, *, fetcher: Fetcher | None = None) -> AnthropicProvider | None:
    """키가 있으면 AnthropicProvider, 없으면 None (기본 모드)."""
    if not settings.anthropic_api_key:
        return None
    return AnthropicProvider(settings, fetcher=fetcher)
