"""공급자·비용 상한·설정 테스트. 실제 API는 부르지 않는다 (가짜 client 주입)."""
from __future__ import annotations

from datetime import date
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from jdlens.ai.provider import (
    SUBMIT_TOOL_NAME,
    WEB_SEARCH_TOOL_TYPE,
    AnthropicProvider,
    BudgetExceeded,
    CostMeter,
    LLMProvider,
    NullProvider,
    ProviderError,
    ReplayProvider,
    ReplayWebTools,
    WebTools,
    make_provider,
)
from jdlens.config import Settings, get_settings

REPLAY = Path(__file__).parent / "fixtures" / "replay"


# ------------------------------------------------------------------ 설정

def test_settings_defaults_without_env(monkeypatch):
    for k in ("JDLENS_MODEL", "JDLENS_MAX_COST_USD", "JDLENS_ALLOW_FETCH"):
        monkeypatch.delenv(k, raising=False)
    s = get_settings()
    assert s.anthropic_api_key is None and not s.ai_enabled
    assert s.model == "claude-sonnet-5-5" and s.max_cost_usd == 0.10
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


SETTINGS = Settings(anthropic_api_key="sk-test-not-real", model="claude-sonnet-5-5", max_cost_usd=0.10)


def test_anthropic_complete_json_extracts_tool_input_and_records_usage():
    client = FakeClient(_tool_response({"answer": "네", "sent_ids": ["duties-2"], "found": True},
                                       inp=1000, out=200, cache_read=3000, cache_write=500))
    p = AnthropicProvider(SETTINGS, client=client)
    assert isinstance(p, LLMProvider) and isinstance(p, WebTools)
    schema = {"type": "object", "properties": {"answer": {"type": "string"}}}
    out = p.complete_json(task="chat", system="시스템 프롬프트", user="질문", schema=schema, max_tokens=800)
    assert out == {"answer": "네", "sent_ids": ["duties-2"], "found": True}

    kw = client.messages.kwargs[0]
    assert kw["model"] == "claude-sonnet-5-5" and kw["max_tokens"] == 800
    assert kw["tools"][0]["name"] == SUBMIT_TOOL_NAME and kw["tools"][0]["input_schema"] == schema
    assert kw["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert kw["system"][0]["text"].startswith("시스템 프롬프트")
    assert kw["messages"] == [{"role": "user", "content": "질문"}]
    # sonnet-5-5는 강제 tool_choice를 거절하므로 auto + 지시문
    assert kw["tool_choice"] == {"type": "auto"} and SUBMIT_TOOL_NAME in kw["system"][0]["text"]

    u = p.usage
    assert u.llm_calls == 1 and u.output_tokens == 200 and u.cache_read_tokens == 3000
    assert u.input_tokens == 1500  # 캐시 쓰기 포함
    expected = (1000 * 2 + 200 * 10 + 3000 * 0.10 + 500 * 2 * 1.25) / 1_000_000
    assert u.cost_usd == pytest.approx(expected) and u.budget_usd == 0.10


def test_anthropic_forced_tool_choice_on_models_that_allow_it():
    client = FakeClient(_tool_response({"ok": True}))
    p = AnthropicProvider(Settings(anthropic_api_key="k", model="claude-haiku-5-5"), client=client)
    p.complete_json(task="t", system="s", user="u", schema={"type": "object"})
    assert client.messages.kwargs[0]["tool_choice"] == {"type": "tool", "name": SUBMIT_TOOL_NAME}
    assert "thinking" not in client.messages.kwargs[0]


def test_anthropic_no_tool_call_or_refusal_raises():
    p = AnthropicProvider(SETTINGS, client=FakeClient(
        NS(stop_reason="end_turn", content=[NS(type="text", text="{}")], usage=_usage()),
        NS(stop_reason="refusal", content=[], usage=_usage()),
    ))
    with pytest.raises(ProviderError, match="도구 호출이 없는"):
        p.complete_json(task="t", system="s", user="u", schema={})
    with pytest.raises(ProviderError, match="거절"):
        p.complete_json(task="t", system="s", user="u", schema={})
    assert p.usage.llm_calls == 2  # 실패한 호출도 토큰은 쓴다


def test_anthropic_budget_blocks_before_request():
    client = FakeClient(_tool_response({}))
    p = AnthropicProvider(Settings(anthropic_api_key="k", max_cost_usd=0.001), client=client)
    with pytest.raises(BudgetExceeded):
        p.complete_json(task="t", system="s", user="u", schema={}, max_tokens=2000)
    assert client.messages.kwargs == [] and p.usage.budget_exhausted


def test_anthropic_web_search_parses_results():
    resp = NS(
        stop_reason="end_turn",
        content=[
            NS(type="server_tool_use", id="srv_1", name="web_search", input={"query": "한빛AI"}),
            NS(type="web_search_tool_result", tool_use_id="srv_1", content=[
                NS(type="web_search_result", url="https://a.example/1", title="소식 1", page_age="2026-11-02",
                   encrypted_content="..."),
                NS(type="web_search_result", url="https://a.example/2", title="소식 2", page_age=None,
                   encrypted_content="..."),
            ]),
            NS(type="web_search_tool_result", tool_use_id="srv_2",
               content=NS(type="web_search_tool_result_error", error_code="max_uses_exceeded")),
            NS(type="text", text="검색했습니다."),
        ],
        usage=_usage(inp=500, out=50, searches=1),
    )
    client = FakeClient(resp)
    p = AnthropicProvider(SETTINGS, client=client)
    results = p.web_search("한빛AI")
    assert results == [
        {"title": "소식 1", "url": "https://a.example/1", "snippet": "2026-11-02"},
        {"title": "소식 2", "url": "https://a.example/2", "snippet": ""},
    ]
    tools = client.messages.kwargs[0]["tools"]
    assert tools == [{"type": WEB_SEARCH_TOOL_TYPE, "name": "web_search", "max_uses": 1}]
    assert p.usage.web_searches == 1
    assert p.usage.cost_usd == pytest.approx((500 * 2 + 50 * 10) / 1_000_000 + 0.01)


def test_anthropic_fetch_page_delegates_to_fetcher():
    seen = []

    def fetcher(url):
        seen.append(url)
        return NS(url=url, final_url=url + "?r=1", text="본문", published_at="2026-11-20", error=None)

    p = AnthropicProvider(SETTINGS, client=FakeClient(), fetcher=fetcher)
    page = p.fetch_page("https://a.example/1")
    assert seen == ["https://a.example/1"]
    assert page["url"] == "https://a.example/1" and page["text"] == "본문"
    assert page["published_at"] == date(2026, 11, 20) and p.usage.pages_fetched == 1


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
    client = FakeClient(_tool_response({"answer": "GPU 클러스터를 운영합니다.", "sent_ids": ["duties-1"], "found": True}))
    r = ai_chat(AnthropicProvider(SETTINGS, client=client), "무슨 일?", posting, ["duties-1"], engine)
    assert r.used_ai and r.value.answer == "GPU 클러스터를 운영합니다."
    assert "[duties-1] GPU 클러스터 운영" in client.messages.kwargs[0]["messages"][0]["content"]
