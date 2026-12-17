"""공급자·비용 상한·설정 테스트. 실제 API는 부르지 않는다 (가짜 client 주입)."""
from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from jdlens.ai.provider import (
    DAILY_SPEND,
    MAX_PAUSE_CONTINUATIONS,
    NO_FORCED_TOOL_CHOICE,
    SUBMIT_TOOL_NAME,
    THINKING_HEADROOM_TOKENS,
    WEB_RESULT_INPUT_TOKENS,
    WEB_SEARCH_USD,
    WEB_SEARCH_TOOL_TYPE,
    AnthropicProvider,
    BudgetExceeded,
    CostMeter,
    DailySpend,
    LLMProvider,
    NullProvider,
    ProviderError,
    ReplayProvider,
    ReplayWebTools,
    WebTools,
    make_provider,
    strict_json_schema,
)
from jdlens.config import Settings, get_settings

REPLAY = Path(__file__).parent / "fixtures" / "replay"


# ------------------------------------------------------------------ 설정

def test_settings_defaults_without_env(monkeypatch):
    for k in ("JDLENS_MODEL", "JDLENS_MAX_COST_USD", "JDLENS_ALLOW_FETCH"):
        monkeypatch.delenv(k, raising=False)
    s = get_settings()
    assert s.anthropic_api_key is None and not s.ai_enabled
    assert s.model == "claude-sonnet-5-5" and s.max_cost_usd == 0.50
    assert s.rate_limit_per_min == 20 and s.allow_fetch is True and s.max_input_chars == 50_000


def test_settings_from_env():
    s = Settings.from_env({
        "ANTHROPIC_API_KEY": "sk-test-not-real", "JDLENS_MODEL": "claude-haiku-5-5",
        "JDLENS_MAX_COST_USD": "0.5", "JDLENS_RATE_LIMIT_PER_MIN": "5", "JDLENS_ALLOW_FETCH": "false",
        "JDLENS_MAX_INPUT_CHARS": "1000",
    })
    assert s.ai_enabled and s.model == "claude-haiku-5-5" and s.max_cost_usd == 0.5
    assert s.rate_limit_per_min == 5 and s.allow_fetch is False and s.max_input_chars == 1000
    assert "sk-test" not in repr(s)


def test_make_provider_none_without_key():
    assert make_provider(Settings()) is None
    assert make_provider(Settings.from_env({})) is None


# ------------------------------------------------------------------ 비용 계산기

def test_cost_meter_prices_and_check():
    m = CostMeter("claude-sonnet-5-5", budget_usd=0.10)
    assert m.cost_of(1_000_000, 0) == pytest.approx(2.0)
    assert m.cost_of(0, 1_000_000) == pytest.approx(10.0)
    m.record(1000, 500, cache_read=2000)
    assert m.usage.llm_calls == 1 and m.usage.cost_usd == pytest.approx(0.002 + 0.005 + 0.0002)
    m.check(chars=2000, max_tokens=1000)  # 추정 0.002+0.01 → 통과
    with pytest.raises(BudgetExceeded):
        m.check(chars=200_000, max_tokens=2000)  # 추정 0.2 + 0.02
    assert m.usage.budget_exhausted


def test_cost_meter_unknown_model_uses_most_expensive():
    m = CostMeter("claude-unknown-9", budget_usd=1)
    assert m.cost_of(0, 1_000_000) == pytest.approx(20.0)


# ------------------------------------------------------------------ Null / Replay

def test_null_provider_raises():
    p = NullProvider()
    assert isinstance(p, LLMProvider)
    with pytest.raises(NotImplementedError):
        p.complete_json(task="x", system="", user="", schema={})


def test_replay_sequence_records_calls_and_usage():
    p = ReplayProvider({"chat": [{"n": 1}, {"n": 2}]})
    assert isinstance(p, LLMProvider)
    assert p.complete_json(task="chat", system="시스템", user="질문", schema={})["n"] == 1
    assert p.complete_json(task="chat", system="시스템", user="질문2", schema={}, max_tokens=50)["n"] == 2
    assert p.tasks_called() == ["chat", "chat"] and p.calls[1]["user"] == "질문2" and p.calls[1]["max_tokens"] == 50
    assert p.usage.llm_calls == 2 and p.usage.input_tokens > 0 and p.usage.cost_usd > 0
    with pytest.raises(KeyError, match="모두 썼습니다"):
        p.complete_json(task="chat", system="", user="", schema={})


def test_replay_missing_task_message():
    p = ReplayProvider(REPLAY / "happy.json")
    with pytest.raises(KeyError, match="nope.*있는 task"):
        p.complete_json(task="nope", system="", user="", schema={})
    assert "_web" not in p._responses and "chat" in p._responses


def test_replay_loads_directory():
    p = ReplayProvider(REPLAY)
    assert {"name_signals", "trends"} <= set(p._responses)


def test_replay_budget_blocks_before_call():
    p = ReplayProvider({"a": [{"x": 1}] * 5}, budget_usd=0.005, fake_input_tokens=100, fake_output_tokens=100)
    p.complete_json(task="a", system="s", user="u", schema={}, max_tokens=200)  # 추정 ~$0.002
    with pytest.raises(BudgetExceeded):
        p.complete_json(task="a", system="s", user="u" * 4000, schema={}, max_tokens=200)
    assert p.usage.llm_calls == 1 and len(p.calls) == 1 and p.usage.budget_exhausted


def test_replay_web_tools():
    w = ReplayWebTools.from_fixture(REPLAY / "happy.json")
    assert isinstance(w, WebTools)
    assert len(w.web_search("아무거나")) == 4
    page = w.fetch_page("https://news.example/hanbit-ai-series-b")
    assert page["url"] == "https://news.example/hanbit-ai-series-b" and "시리즈 B" in page["text"]
    with pytest.raises(ProviderError):
        w.fetch_page("https://missing.example/")


# ------------------------------------------------------------------ Anthropic (가짜 client)

class FakeMessages:
    def __init__(self, responses):
        self._responses = list(responses)
        self.kwargs: list[dict] = []

    def create(self, **kwargs):
        self.kwargs.append(kwargs)
        return self._responses.pop(0)

    @contextmanager
    def stream(self, **kwargs):
        """검색(A53): 응답의 블록을 하나씩 흘려 보낸다. 끝까지 읽었는지는 read에 남는다."""
        self.kwargs.append(kwargs)
        response = self._responses.pop(0)
        self.read: list[str] = []

        class Stream:
            def __iter__(s):
                for block in response.content:
                    self.read.append(block.type)
                    yield NS(type="content_block_start", content_block=block)

            def get_final_message(s):
                return response

        yield Stream()


class FakeClient:
    def __init__(self, *responses):
        self.messages = FakeMessages(responses)


def _usage(inp=1000, out=200, cache_read=0, cache_write=0, searches=0):
    return NS(input_tokens=inp, output_tokens=out, cache_read_input_tokens=cache_read,
              cache_creation_input_tokens=cache_write,
              server_tool_use=NS(web_search_requests=searches) if searches else None)


def _tool_response(data, **usage):
    return NS(
        stop_reason="tool_use",
        content=[NS(type="text", text="결과를 제출합니다."),
                 NS(type="tool_use", id="toolu_1", name=SUBMIT_TOOL_NAME, input=data)],
        usage=_usage(**usage),
    )


def _json_response(data, stop="end_turn", **usage):
    """구조화 출력(output_config.format) 응답: thinking 블록 + JSON 텍스트 블록."""
    return NS(
        stop_reason=stop,
        content=[NS(type="thinking", thinking=""), NS(type="text", text=json.dumps(data, ensure_ascii=False))],
        usage=_usage(**usage),
    )


SETTINGS = Settings(anthropic_api_key="sk-test-not-real", model="claude-sonnet-5-5", max_cost_usd=0.10)


def _prov(settings=SETTINGS, *responses, **kw):
    client = FakeClient(*responses)
    kw.setdefault("daily", DailySpend())  # 전역 하루 누계를 건드리지 않는다
    return AnthropicProvider(settings, client=client, **kw), client


def test_anthropic_complete_json_structured_output_and_usage():
    p, client = _prov(SETTINGS, _json_response({"answer": "네", "sent_ids": ["duties-2"], "found": True},
                                               inp=1000, out=200, cache_read=3000, cache_write=500))
    assert isinstance(p, LLMProvider) and isinstance(p, WebTools)
    schema = {"type": "object", "properties": {"answer": {"type": "string", "minLength": 1},
                                               "sent_ids": {"type": "array", "items": {"type": "string"}, "default": []}}}
    out = p.complete_json(task="chat", system="시스템 프롬프트", user="질문", schema=schema, max_tokens=800)
    assert out == {"answer": "네", "sent_ids": ["duties-2"], "found": True}

    kw = client.messages.kwargs[0]
    assert kw["model"] == "claude-sonnet-5-5" and kw["max_tokens"] == 800  # between_tools: 생각 여유 없음
    assert kw["thinking"] == {"type": "between_tools"}
    assert "tools" not in kw and "tool_choice" not in kw
    fmt = kw["output_config"]["format"]
    assert fmt["type"] == "json_schema"
    assert fmt["schema"]["additionalProperties"] is False
    assert fmt["schema"]["required"] == ["answer", "sent_ids"]
    assert "minLength" not in fmt["schema"]["properties"]["answer"]
    assert "default" not in fmt["schema"]["properties"]["sent_ids"]
    assert kw["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert kw["system"][0]["text"] == "시스템 프롬프트"
    assert kw["messages"] == [{"role": "user", "content": "질문"}]

    u = p.usage
    assert u.llm_calls == 1 and u.output_tokens == 200 and u.cache_read_tokens == 3000
    assert u.input_tokens == 1000 and u.cache_write_tokens == 500
    expected = (1000 * 2 + 200 * 10 + 3000 * 0.10 + 500 * 2 * 1.25) / 1_000_000
    assert u.cost_usd == pytest.approx(expected) and u.budget_usd == 0.10


def test_strict_json_schema_nested_objects():
    s = strict_json_schema({"type": "object", "properties": {"items": {"type": "array", "minItems": 1, "items": {
        "type": "object", "properties": {"x": {"type": "integer", "minimum": 1}}}}}})
    inner = s["properties"]["items"]["items"]
    assert inner["additionalProperties"] is False and inner["required"] == ["x"]
    assert "minimum" not in inner["properties"]["x"] and "minItems" not in s["properties"]["items"]


def test_anthropic_opus_5_5_no_thinking_param_low_effort_and_headroom():
    p, client = _prov(Settings(anthropic_api_key="k", model="claude-opus-5-5", max_cost_usd=1.0), _json_response({"ok": True}))
    assert p.complete_json(task="t", system="s", user="u", schema={"type": "object"}, max_tokens=1000) == {"ok": True}
    kw = client.messages.kwargs[0]
    assert "thinking" not in kw  # opus-5-5는 thinking을 끌 수 없다: 인자를 보내지 않는다
    assert kw["output_config"]["effort"] == "low" and kw["output_config"]["format"]["type"] == "json_schema"
    assert kw["max_tokens"] == 1000 + THINKING_HEADROOM_TOKENS
    assert "tool_choice" not in kw


def test_anthropic_budget_estimate_uses_actual_max_tokens():
    # opus-5-5: 답 1000 + 생각 여유 2048 = 3048 출력 토큰 × $20/M ≈ $0.061 → 상한 0.05면 막힌다
    p, client = _prov(Settings(anthropic_api_key="k", model="claude-opus-5-5", max_cost_usd=0.05), _json_response({}))
    with pytest.raises(BudgetExceeded):
        p.complete_json(task="t", system="s", user="u", schema={}, max_tokens=1000)
    assert client.messages.kwargs == []


def test_anthropic_unknown_model_uses_tool_with_auto_choice():
    p, client = _prov(Settings(anthropic_api_key="k", model="claude-future-9", max_cost_usd=1.0), _tool_response({"ok": True}))
    assert p.complete_json(task="t", system="s", user="u", schema={"type": "object"}) == {"ok": True}
    kw = client.messages.kwargs[0]
    assert kw["tool_choice"] == {"type": "auto"} and SUBMIT_TOOL_NAME in kw["system"][0]["text"]
    assert "strict" not in kw["tools"][0] and "thinking" not in kw and "output_config" not in kw
    assert kw["max_tokens"] == 2000 + THINKING_HEADROOM_TOKENS  # 모르는 모델은 생각 여유를 잡는다


def test_anthropic_forced_tool_choice_only_on_documented_models():
    p, client = _prov(Settings(anthropic_api_key="k", model="claude-sonnet-4-5"), _tool_response({"ok": True}))
    p.complete_json(task="t", system="s", user="u", schema={"type": "object"})
    assert client.messages.kwargs[0]["tool_choice"] == {"type": "tool", "name": SUBMIT_TOOL_NAME}
    assert "thinking" not in client.messages.kwargs[0]
    for m in ("claude-mythos-5-1", "claude-mythos-5-2", "claude-fable-5-2", "claude-opus-5-5", "claude-sonnet-5-5"):
        assert m in NO_FORCED_TOOL_CHOICE


def test_anthropic_bad_json_or_refusal_raises():
    p, _ = _prov(SETTINGS,
                 NS(stop_reason="end_turn", content=[NS(type="text", text="JSON이 아닙니다")], usage=_usage()),
                 NS(stop_reason="refusal", content=[], usage=_usage()),
                 _json_response({"a": 1}, stop="max_tokens"),
                 NS(stop_reason="end_turn", content=[NS(type="text", text='설명 {"a": 2} 끝')], usage=_usage()))
    with pytest.raises(ProviderError, match="JSON"):
        p.complete_json(task="t", system="s", user="u", schema={})
    with pytest.raises(ProviderError, match="거절"):
        p.complete_json(task="t", system="s", user="u", schema={})
    with pytest.raises(ProviderError, match="max_tokens"):
        p.complete_json(task="t", system="s", user="u", schema={})
    assert p.complete_json(task="t", system="s", user="u", schema={}) == {"a": 2}  # 앞뒤 글이 붙어도 객체만 읽는다
    assert p.usage.llm_calls == 4  # 실패한 호출도 토큰은 쓴다


def test_anthropic_tool_path_no_tool_call_raises():
    p, _ = _prov(Settings(anthropic_api_key="k", model="claude-future-9"),
                 NS(stop_reason="end_turn", content=[NS(type="text", text="{}")], usage=_usage()))
    with pytest.raises(ProviderError, match="도구 호출이 없는"):
        p.complete_json(task="t", system="s", user="u", schema={})


def test_anthropic_budget_blocks_before_request():
    p, client = _prov(Settings(anthropic_api_key="k", max_cost_usd=0.001), _json_response({}))
    with pytest.raises(BudgetExceeded):
        p.complete_json(task="t", system="s", user="u", schema={}, max_tokens=2000)
    assert client.messages.kwargs == [] and p.usage.budget_exhausted


def test_anthropic_client_timeout_and_retries(monkeypatch):
    import sys
    import types

    seen = {}

    class Spy:
        def __init__(self, **kw):
            seen.update(kw)

    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(Anthropic=Spy))
    AnthropicProvider(Settings(anthropic_api_key="k"), daily=DailySpend())
    assert seen["timeout"] == 60.0 and seen["max_retries"] == 1


def _search_block(*items):
    return NS(type="web_search_tool_result", tool_use_id="srv_1", content=[
        NS(type="web_search_result", url=u, title=t, page_age=a, encrypted_content="...") for u, t, a in items])


def test_anthropic_web_search_parses_results():
    resp = NS(
        stop_reason="end_turn",
        content=[
            NS(type="server_tool_use", id="srv_1", name="web_search", input={"query": "한빛AI"}),
            _search_block(("https://a.example/1", "소식 1", "2026-11-02"), ("https://a.example/2", "소식 2", None)),
            NS(type="web_search_tool_result", tool_use_id="srv_2",
               content=NS(type="web_search_tool_result_error", error_code="max_uses_exceeded")),
            NS(type="text", text="검색했습니다."),
        ],
        usage=_usage(inp=500, out=50, searches=1),
    )
    p, client = _prov(SETTINGS, resp)
    results = p.web_search("한빛AI")
    assert results == [
        {"title": "소식 1", "url": "https://a.example/1", "page_age": "2026-11-02"},
        {"title": "소식 2", "url": "https://a.example/2", "page_age": ""},
    ]
    tools = client.messages.kwargs[0]["tools"]
    assert tools == [{"type": WEB_SEARCH_TOOL_TYPE, "name": "web_search", "max_uses": 1,
                      "user_location": {"type": "approximate", "country": "KR", "timezone": "Asia/Seoul"}}]  # A58
    assert WEB_SEARCH_TOOL_TYPE == "web_search_20250305"  # 목록만 필요: 기본판 (동적 필터링 없음)
    assert p.usage.web_searches == 0  # 횟수는 pipeline 래퍼가 센다 (비용만 여기서)
    assert client.messages.kwargs[0]["model"] == "claude-haiku-5-5"  # 검색은 값싼 모델 (A48)
    # 결과가 오면 끊고, 호출 전에 잡은 추정값을 쓴 것으로 센다 (A53)
    params = client.messages.kwargs[0]
    chars = len("한빛AI") + 200
    assert p.usage.cost_usd == pytest.approx(
        p.meter.estimate(chars, params["max_tokens"], WEB_SEARCH_USD, WEB_RESULT_INPUT_TOKENS, "claude-haiku-5-5"))
    assert client.messages.read[-1] == "web_search_tool_result"  # 뒤의 요약은 받지 않는다


def test_anthropic_web_search_without_results_reads_to_the_end():
    p, client = _prov(SETTINGS, NS(stop_reason="end_turn", content=[
        NS(type="web_search_tool_result", tool_use_id="s", content=NS(type="web_search_tool_result_error", error_code="unavailable")),
        NS(type="text", text="없음")], usage=_usage(inp=500, out=50)))
    assert p.web_search("q") == [] and client.messages.read == ["web_search_tool_result", "text"]
    assert p.usage.cost_usd == pytest.approx((500 * 0.1 + 50 * 0.5) / 1_000_000)


def test_anthropic_web_search_pause_turn_bounded():
    paused = lambda: NS(stop_reason="pause_turn", container=NS(id="cont_1"),
                        content=[NS(type="server_tool_use", id="srv_1", name="web_search", input={})], usage=_usage(inp=100, out=10))
    p, client = _prov(SETTINGS, *(paused() for _ in range(4)))
    assert p.web_search("q") == []
    assert len(client.messages.kwargs) == 1 + MAX_PAUSE_CONTINUATIONS == 3
    second = client.messages.kwargs[1]
    assert second["messages"][0]["role"] == "user" and second["messages"][1]["role"] == "assistant"
    assert len(second["messages"]) == 2 and second["container"] == "cont_1"
    assert len(client.messages.kwargs[2]["messages"]) == 3  # 사용자 + 멈춘 응답 2개 (추가 "계속" 메시지 없음)


def test_anthropic_web_search_limits_domains():
    p, client = _prov(SETTINGS, NS(stop_reason="end_turn", content=[], usage=_usage()))
    p.web_search("q", ("a.example", "b.example"))
    assert client.messages.kwargs[0]["tools"][0]["allowed_domains"] == ["a.example", "b.example"]


def test_anthropic_news_tasks_use_cheap_model():
    """동향의 검색어·고르기만 값싼 모델로 돌고, 비용도 그 모델 단가로 센다 (A48)."""
    p, client = _prov(SETTINGS, _json_response({}, inp=10_000, out=0), _json_response({}, inp=1000, out=0))
    p.complete_json(task="trends_pick", system="s", user="u", schema={}, max_tokens=100)
    assert p.usage.cost_usd == pytest.approx(0.001)
    p.complete_json(task="trends", system="s", user="u", schema={}, max_tokens=100)
    assert p.usage.cost_usd == pytest.approx(0.001 + 0.002)
    assert [k["model"] for k in client.messages.kwargs] == ["claude-haiku-5-5", "claude-sonnet-5-5"]


def test_anthropic_web_search_budget_counts_injected_results():
    # Haiku: 출력 (1024+2048) × $0.5/M ≈ 0.0015 + 검색 0.01 = 0.0115 → 결과 주입 추정(20000 × $0.1/M = 0.002)까지 더하면 0.0135
    p, client = _prov(Settings(anthropic_api_key="k", max_cost_usd=0.0125), _json_response({}))
    with pytest.raises(BudgetExceeded):
        p.web_search("q")
    assert client.messages.kwargs == []


# ------------------------------------------------------------------ 하루 상한

def test_daily_spend_cap_blocks_and_resets_at_utc_midnight():
    day = [date(2026, 12, 13)]
    daily = DailySpend(clock=lambda: day[0])
    s = Settings(anthropic_api_key="k", max_cost_usd=1.0, daily_max_cost_usd=0.02)
    p1, _ = _prov(s, _json_response({}, inp=1000, out=1000), daily=daily)
    p1.complete_json(task="t", system="s", user="u", schema={}, max_tokens=500)
    assert daily.spent == pytest.approx((1000 * 2 + 1000 * 10) / 1_000_000)  # 예약이 실제 비용으로 바뀐다
    p2, c2 = _prov(s, _json_response({}), daily=daily)  # 다른 실행이어도 같은 하루 누계
    with pytest.raises(BudgetExceeded, match="하루"):
        p2.complete_json(task="t", system="s", user="u", schema={}, max_tokens=1000)
    assert c2.messages.kwargs == [] and p2.usage.budget_exhausted
    day[0] = date(2026, 12, 14)
    assert daily.spent == 0.0
    p2.usage.budget_exhausted = False
    p3, c3 = _prov(s, _json_response({}), daily=daily)
    p3.complete_json(task="t", system="s", user="u", schema={}, max_tokens=1000)
    assert len(c3.messages.kwargs) == 1


def test_daily_spend_thread_safe_reservations():
    import threading

    daily = DailySpend(clock=lambda: date(2026, 12, 13))
    ok = []

    def worker():
        if daily.reserve(0.01, 0.5) is not None:
            ok.append(1)

    ts = [threading.Thread(target=worker) for _ in range(200)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(ok) == 50 and daily.spent == pytest.approx(0.5)


def test_settings_daily_cap_from_env():
    assert Settings().daily_max_cost_usd == 5.0
    assert Settings.from_env({"JDLENS_DAILY_MAX_COST_USD": "1.5"}).daily_max_cost_usd == 1.5


def test_anthropic_uses_global_daily_tracker_by_default():
    p = AnthropicProvider(SETTINGS, client=FakeClient())
    assert p.meter.daily is DAILY_SPEND and p.meter.daily_cap_usd == 5.0


def test_anthropic_fetch_page_delegates_to_fetcher():
    seen = []

    def fetcher(url):
        seen.append(url)
        return NS(url=url, final_url=url + "?r=1", text="본문", published_at="2026-11-20", error=None)

    p = AnthropicProvider(SETTINGS, client=FakeClient(), fetcher=fetcher, daily=DailySpend())
    page = p.fetch_page("https://a.example/1")
    assert seen == ["https://a.example/1"]
    assert page["url"] == "https://a.example/1" and page["text"] == "본문"
    assert page["published_at"] == date(2026, 11, 20) and p.usage.pages_fetched == 0


def test_anthropic_fetch_page_errors():
    p = AnthropicProvider(SETTINGS, client=FakeClient(), fetcher=lambda u: {"error": "차단된 주소"})
    with pytest.raises(ProviderError, match="차단된 주소"):
        p.fetch_page("http://10.0.0.1/")
    p2 = AnthropicProvider(SETTINGS.model_copy(update={"allow_fetch": False}), client=FakeClient(),
                           fetcher=lambda u: {"text": "x"})
    with pytest.raises(ProviderError, match="꺼져"):
        p2.fetch_page("https://a.example/")
    p3 = AnthropicProvider(SETTINGS, client=FakeClient())
    with pytest.raises(ProviderError, match="fetcher"):
        p3.fetch_page("https://a.example/")


def test_enrich_with_anthropic_fake_client_end_to_end():
    """AnthropicProvider → enrich 경로: 도구 입력이 Draft 검증을 거쳐 ChatAnswer가 된다."""
    from jdlens.ai.enrich import ai_chat
    from jdlens.models import ChatAnswer, Posting, Sentence

    posting = Posting(sentences=[Sentence(sent_id="duties-1", section="duties", text="GPU 클러스터 운영")])
    engine = ChatAnswer(question="q", answer="엔진", sent_ids=["duties-1"], found=True)
    client = FakeClient(_json_response({"answer": "GPU 클러스터를 운영합니다.", "sent_ids": ["duties-1"], "found": True}))
    r = ai_chat(AnthropicProvider(SETTINGS, client=client, daily=DailySpend()), "무슨 일?", posting, ["duties-1"], engine)
    assert r.used_ai and r.value.answer == "GPU 클러스터를 운영합니다."
    assert "[duties-1] GPU 클러스터 운영" in client.messages.kwargs[0]["messages"][0]["content"]


def test_cli_profile_flag_enables_ai_mode_without_key():
    from jdlens.ai.provider import AnthropicProvider, make_provider
    from jdlens.config import Settings

    assert Settings.from_env({}).ai_enabled is False
    s = Settings.from_env({"JDLENS_USE_CLI_PROFILE": "true"})
    assert s.ai_enabled is True and s.anthropic_api_key is None
    p = make_provider(s)
    assert isinstance(p, AnthropicProvider)  # 클라이언트 생성만, 호출은 없음


def test_strict_schema_keeps_fields_named_like_keywords():
    """회귀 (A19): 제안의 'minimum' 필드가 JSON 스키마 키워드 'minimum'으로 오인돼 지워지면
    모델이 그 필드를 못 보고, 모든 AI 제안이 형식 오류로 떨어진다."""
    from pydantic import BaseModel

    from jdlens.ai import enrich
    from jdlens.ai.provider import strict_json_schema

    for name in dir(enrich):
        obj = getattr(enrich, name)
        if isinstance(obj, type) and issubclass(obj, BaseModel) and name.endswith("Draft") and obj.__module__ == enrich.__name__:
            s = strict_json_schema(enrich.schema_of(obj))
            assert set(s["properties"]) == set(obj.model_fields), name
    s = strict_json_schema(enrich.schema_of(enrich.ProposalsDraft))
    item = s["properties"]["proposals"]["items"]
    assert {"minimum", "extension"} <= set(item["properties"]) and "minimum" in item["required"]
    assert "maxLength" not in str(s)
