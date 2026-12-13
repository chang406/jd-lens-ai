"""화면 스모크 테스트 (F8). Streamlit AppTest로, 실제 API 대신 가짜 run_agent를 쓴다."""
from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from jdlens import agent  # noqa: E402
from jdlens.agent import AgentEvent, AgentRun  # noqa: E402
from jdlens.models import Report  # noqa: E402
from conftest import NOW, TODAY  # noqa: E402

APP = Path(__file__).resolve().parents[1] / "app.py"
POSTING = "[주요 업무]\n- 반복되는 장애를 해결하고, 자동화 스크립트로 만들어 표준화하는 것을 가장 중요하게 생각합니다."


@pytest.fixture
def fake_agent(monkeypatch, strong_signal):
    calls = {}

    def fake_run_agent(posting, **kwargs):
        calls.update(kwargs, posting=posting)
        kwargs["on_event"](AgentEvent("A", "tool_call", "compare_with_baseline", "duties-1"))
        report = Report(signals=[strong_signal], common=["Python 개발 경험"], fetched_at=NOW, as_of=TODAY,
                        prep_weeks=kwargs["prep_weeks"], verified=True)
        return AgentRun(report, [AgentEvent("A", "tool_call", "compare_with_baseline")])

    monkeypatch.setattr(agent, "run_agent", fake_run_agent)
    return calls


def test_app_renders_report_from_pasted_posting(fake_agent):
    at = AppTest.from_file(str(APP), default_timeout=10).run()
    at.text_area[0].input(POSTING)
    at.button[0].click().run()

    assert not at.exception
    assert fake_agent["materials_text"] is None and fake_agent["with_rewrites"] is False
    assert fake_agent["include_trends"] is True and fake_agent["include_proposals"] is False
    assert fake_agent["posting"].sentences[0].section == "duties"
    texts = " ".join(m.value for m in at.markdown)
    assert "해결→자동화→표준화→제품 개선" in texts and "(강함)" in texts
    assert [e.label for e in at.expander if "공통 요구" in e.label]


def test_app_asks_for_paste_when_no_input(fake_agent):
    at = AppTest.from_file(str(APP), default_timeout=10).run()
    at.button[0].click().run()

    assert not at.exception
    assert "공고를 가져오지 못했습니다" in at.error[0].value
    assert fake_agent == {}


def test_app_combines_pasted_materials(fake_agent):
    at = AppTest.from_file(str(APP), default_timeout=10).run()
    at.text_area[0].input(POSTING)
    at.checkbox[1].check().run()  # 포트폴리오 제안을 켜면 준비 기간이 나타난다
    assert [r.label for r in at.radio if "준비 기간" in r.label]
    at.text_area[0].input(POSTING)
    at.text_area[1].input("GPU 서버 4대 운영")
    at.radio[0].set_value(3)
    at.button[0].click().run()

    assert not at.exception
    assert fake_agent["materials_text"] == "[자료: 붙여넣은 자료]\nGPU 서버 4대 운영"
    assert fake_agent["include_proposals"] is True and fake_agent["prep_weeks"] == 3


def test_prep_time_hidden_when_proposals_off(fake_agent):
    at = AppTest.from_file(str(APP), default_timeout=10).run()
    assert not [r for r in at.radio if "준비 기간" in r.label]


def test_app_warns_on_bad_github_link(fake_agent):
    at = AppTest.from_file(str(APP), default_timeout=10).run()
    at.text_area[0].input(POSTING)
    at.text_area[2].input("https://gitlab.com/me/x")
    at.button[0].click().run()

    assert "GitHub 저장소 주소가 아닙니다" in at.warning[0].value
    assert fake_agent["materials_text"] is None
