"""진행 알림·중간 결과·동시 실행 (DECISION A46). 키·네트워크 없음."""
from __future__ import annotations

import copy
import json
import threading
import time
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jdlens import pipeline
from jdlens.ai.provider import BudgetExceeded, CostMeter, DailySpend, ReplayProvider, ReplayWebTools
from jdlens.config import Settings
from jdlens.intake.posting import parse_posting
from jdlens.models import AnalyzeOptions
from jdlens.web.app import NDJSON, create_app

FIX = Path(__file__).parent / "fixtures"
TEXT = (FIX / "posting_synthetic_a.txt").read_text(encoding="utf-8")
HAPPY = json.loads((FIX / "replay" / "pipeline_happy.json").read_text(encoding="utf-8"))
MATERIALS = ("사내 배치 서버 장애가 반복되어 Python 스크립트로 재시작을 자동화했습니다.\n"
             "Docker로 학습 환경을 묶어 팀원 5명이 같은 환경을 쓰도록 했습니다.\n장애 대응 기록을 위키에 정리했습니다.")
OPTS = AnalyzeOptions(want_trends=True, company="한빛AI")
TODAY = date(2026, 12, 13)


class Fake(ReplayProvider):
    """단계마다 잠깐 걸리고, 동시에 몇 개가 도는지 센다."""

    def __init__(self, delay: float = 0.0, data: dict | None = None, budget: float = 0.5) -> None:
        super().__init__(copy.deepcopy(data or HAPPY), budget_usd=budget)
        self._web = ReplayWebTools.from_fixture(copy.deepcopy(HAPPY))
        self.delay, self.active, self.peak, self._n = delay, 0, 0, threading.Lock()

    def complete_json(self, **kw):
        with self._n:
            self.active += 1
            self.peak = max(self.peak, self.active)
        time.sleep(self.delay)
        try:
            return super().complete_json(**kw)
        finally:
            with self._n:
                self.active -= 1

    def web_search(self, query, domains=None):
        return self._web.web_search(query, domains)

    def fetch_page(self, url):
        return self._web.fetch_page(url)


def _analyze(provider=None, materials=MATERIALS, opts=OPTS, progress=None):
    kw = {"progress": progress} if progress else {}
    return pipeline.analyze(parse_posting(TEXT, title="[한빛AI] ML 플랫폼 엔지니어"), materials, opts,
                            provider, provider, TODAY, **kw)


def _dump(report) -> dict:
    d = report.model_dump(mode="json", exclude={"generated_at"})
    d["usage"]["cost_usd"] = round(d["usage"]["cost_usd"], 9)  # 더하는 순서에 따라 끝자리만 달라진다
    return d


# ------------------------------------------------------------------ 파이프라인


def test_steps_are_reported_when_they_really_happen():
    seen: list[tuple[str, str]] = []
    partial = []

    def progress(step, state, report=None):
        seen.append((step, state))
        if report is not None:
            partial.append(report)

    provider = Fake(delay=0.02)
    final = _analyze(provider, progress=progress)
    assert provider.peak >= 2  # 기다릴 필요 없는 단계는 함께 돈다
    for step in ("rules", "signals", "materials", "company", "trends", "rewrites", "proposals"):
        assert seen.index((step, "start")) < seen.index((step, "done")), step
    assert seen.index(("proposals", "start")) > max(seen.index(("materials", "done")), seen.index(("trends", "done")))
    assert set(partial[0].pending) == {"signals", "materials", "company", "trends", "proposals", "rewrites"}
    assert final.pending == []


def test_partial_reports_are_verified_and_never_change_later():
    partial = []
    final = _dump(_analyze(Fake(), progress=lambda s, st, r=None: partial.append(_dump(r)) if r else None))
    keys = {"signals": "signals", "materials": "diagnoses", "trends": "facts", "proposals": "proposals", "rewrites": "rewrites"}
    assert len(partial) >= 5
    for rep in partial:
        assert rep["gates"] == final["gates"] and rep["judgements"] == final["judgements"]
        for part, key in keys.items():
            assert rep[key] == ([] if part in rep["pending"] else final[key]), (part, rep["pending"])


def test_same_responses_give_same_report_whatever_finishes_first():
    broken = {**HAPPY, "diagnose": {"__error__": "x"}, "rewrite": {"__error__": "x"}}
    reports = [_dump(_analyze(Fake(delay=d, data=broken))) for d in (0.0, 0.01, 0.0, 0.02)]
    assert all(r == reports[0] for r in reports)


def test_no_signals_skips_dependent_steps():
    seen = []
    p = Fake()
    r = pipeline.analyze(parse_posting("자격 요건\n- Python 경험\n- Linux 경험"), MATERIALS, AnalyzeOptions(), p, None, TODAY,
                         progress=lambda s, st, rep=None: seen.append(s))
    assert r.signals == [] and p.calls == [] and set(seen) == {"rules"} and r.pending == []


def test_stopping_from_progress_stops_before_next_ai_call():
    class Stop(Exception):
        pass

    def progress(step, state, report=None):
        if (step, state) == ("signals", "done"):
            raise Stop

    p = Fake()
    with pytest.raises(Stop):
        _analyze(p, progress=progress)
    time.sleep(0.05)  # 먼저 시작해 둔 회사 자료 찾기(A53)는 돌 수 있지만, 신호를 기다리는 단계는 시작하지 않는다
    assert set(p.tasks_called()) <= {"name_signals", "company_pick", "trends_queries", "trends_pick"}


def test_company_sources_are_searched_while_signals_are_named():
    """회사 사이트·기사 찾기는 AI 신호를 기다리지 않는다. 결과는 나중에 찾을 때와 같다 (A53)."""
    searched = threading.Event()

    class Waits(Fake):
        def complete_json(self, **kw):
            if kw["task"] == "name_signals":
                assert searched.wait(5), "신호가 끝나기 전에 검색이 시작되지 않았다"
            return super().complete_json(**kw)

        def web_search(self, query, domains=None):
            searched.set()
            return super().web_search(query, domains)

    early = _dump(_analyze(Waits()))
    assert not any("오류" in n for n in early["notices"]) and early["facts"] and early["company_profile"]["posts"]
    p = Fake(budget=pipeline.AHEAD_MIN_USD - 0.01)  # 예산이 빠듯하면 공고 신호가 먼저다
    late = _dump(_analyze(p))
    assert p.tasks_called()[0] == "name_signals"
    for d in (early, late):
        d["usage"].pop("budget_usd")
    assert early == late


def test_leaving_stops_searches_that_started_early():
    class Stop(Exception):
        pass

    gate = threading.Event()

    class Slow(Fake):
        def complete_json(self, **kw):
            if kw["task"] == "trends_queries":
                gate.wait(5)
            return super().complete_json(**kw)

    def progress(step, state, report=None):
        if (step, state) == ("signals", "done"):
            raise Stop

    p = Slow()
    with pytest.raises(Stop):
        _analyze(p, progress=progress)
    gate.set()
    time.sleep(0.1)
    assert "trends_queries" in p.tasks_called() and "trends_pick" not in p.tasks_called()  # 검색부터 막힌다


def test_cost_cap_counts_calls_in_flight():
    """동시에 도는 호출의 추정 비용까지 합쳐 실행당 상한을 넘지 않는다."""
    daily = DailySpend()
    meter = CostMeter("claude-sonnet-5-5", 0.05, daily=daily, daily_cap_usd=1.0)
    gate, results = threading.Barrier(3), []

    def call():
        gate.wait()
        try:
            meter.check(chars=10, max_tokens=2000)  # 추정 약 $0.02
            results.append("ok")
        except BudgetExceeded:
            results.append("over")
        gate.wait()

    threads = [threading.Thread(target=call) for _ in range(3)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == ["ok", "ok", "over"]
    assert daily.spent == pytest.approx(2 * meter.estimate(10, 2000))


# ------------------------------------------------------------------ 웹 스트림


def _client(provider=None, ai=True) -> TestClient:
    s = Settings(anthropic_api_key="sk-test" if ai else None, rate_limit_per_min=1000)
    return TestClient(create_app(s, provider_factory=lambda _: (provider or Fake()) if ai else None),
                      raise_server_exceptions=False)


def _events(r) -> list[dict]:
    assert r.headers["content-type"].startswith(NDJSON), r.text
    return [json.loads(ln) for ln in r.text.splitlines() if ln.strip()]


BODY = {"text": TEXT, "materials": MATERIALS, "want_trends": True, "company": "한빛AI"}


def test_stream_sends_plan_steps_partials_and_final():
    ev = _events(_client().post("/api/analyze", json=BODY, headers={"Accept": NDJSON}))
    plan = [s["id"] for s in ev[0]["steps"]]
    assert ev[0]["event"] == "plan" and plan == ["posting", "rules", "signals", "materials", "company", "trends", "rewrites", "proposals"]
    # 함께 도는 단계만 한 줄로 묶는다 (A49)
    groups = {s["id"]: s["group"] for s in ev[0]["steps"] if "group" in s}
    assert set(groups) == {"materials", "company", "trends", "rewrites"}
    assert set(groups.values()) == {"내 자료·회사 소식·이력서 문장을 함께 살피는 중"}
    started = [e["step"] for e in ev if e["event"] == "step" and e["state"] == "start"]
    assert set(started) == set(plan)  # 목록에 적은 단계는 모두 실제로 돈다
    assert [e["event"] for e in ev].count("report") >= 5 and ev[-1]["event"] == "done"
    assert ev[-1]["report"]["pending"] == [] and ev[-1]["report"]["signals"]


@pytest.mark.parametrize("change,group,ids", [
    ({"want_trends": False}, "내 자료·이력서 문장을 함께 살피는 중", ["materials", "rewrites"]),
    ({"materials": None}, "회사 소식을 함께 살피는 중", ["company", "trends"]),
])
def test_plan_groups_only_steps_of_this_request(change, group, ids):
    ev = _events(_client().post("/api/analyze", json={**BODY, **change}, headers={"Accept": NDJSON}))
    mid = [s for s in ev[0]["steps"] if s["id"] in ("materials", "company", "trends", "rewrites")]
    assert [s["id"] for s in mid] == ids and {s.get("group") for s in mid} == {group}


def test_stream_final_equals_plain_json():
    plain = _client().post("/api/analyze", json=BODY)
    assert plain.headers["content-type"].startswith("application/json")
    stream = _events(_client().post("/api/analyze", json=BODY, headers={"Accept": NDJSON}))[-1]["report"]
    a, b = plain.json(), stream
    for d in (a, b):
        d.pop("generated_at")
        d["usage"]["cost_usd"] = round(d["usage"]["cost_usd"], 9)
    assert a == b


def test_stream_basic_mode_and_upload_plan():
    c = _client(ai=False)
    ev = _events(c.post("/api/analyze/upload", data={"text": TEXT}, headers={"Accept": NDJSON},
                        files=[("files", ("a.txt", MATERIALS.encode(), "text/plain"))]))
    assert [s["id"] for s in ev[0]["steps"]] == ["files", "posting", "rules"]
    assert not any(e["event"] == "report" for e in ev) and ev[-1]["report"]["diagnoses"]


def test_stream_errors_come_as_event():
    c = _client()
    ev = _events(c.post("/api/analyze/upload", data={"text": TEXT}, headers={"Accept": NDJSON},
                        files=[("files", ("a.hwp", b"x", ""))]))
    assert ev[-1]["event"] == "error" and ev[-1]["status"] == 415
    assert ev[-1]["body"]["field"] == "materials" and ev[-1]["body"]["file"] == "a.hwp"
    assert c.post("/api/analyze", json={"text": 3}, headers={"Accept": NDJSON}).status_code == 422


def test_stream_hides_internal_errors(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("secret /etc/passwd")

    monkeypatch.setattr(pipeline, "analyze", boom)
    r = _client().post("/api/analyze", json=BODY, headers={"Accept": NDJSON})
    assert "secret" not in r.text and _events(r)[-1]["status"] == 500


def test_ui_follows_server_events_not_a_timer():
    js = (Path(pipeline.__file__).parent / "web" / "static" / "app.js").read_text(encoding="utf-8")
    assert 'ev.event === "step") markProgress(' in js and "3200" not in js
    assert "job.abort()" in js
