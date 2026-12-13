"""실제 Claude API를 부르는 종단 테스트 (PRD C5).

기본 실행(`pytest`)에서는 빠진다. 비용이 들므로 사용자 승인 후에만 돌린다:
    ANTHROPIC_API_KEY=... pytest -m e2e
"""
from __future__ import annotations

import os

import pytest

from jdlens.ai.provider import make_provider
from jdlens.config import get_settings
from jdlens.models import AnalyzeOptions
from jdlens.pipeline import analyze_text

pytestmark = pytest.mark.e2e

POSTING = """[주요 업무]
- 고객사 폐쇄망 환경에 AI 서비스를 설치하고, 반복되는 설치 문제를 사전 점검 스크립트로 만들어 표준화합니다.
[자격 요건]
- Python 개발 경험
- Docker 사용 경험
[우대 사항]
- 장애 대응 과정을 문서로 남겨 본 경험
"""


@pytest.mark.skipif(not os.environ.get("ANTHROPIC_API_KEY"), reason="ANTHROPIC_API_KEY 없음")
def test_ai_mode_end_to_end_under_budget():
    settings = get_settings()
    provider = make_provider(settings)
    assert provider is not None
    report = analyze_text(POSTING, materials_text="- Python으로 설치 점검 스크립트 개발", options=AnalyzeOptions(prep_weeks=1), provider=provider)
    assert report.mode == "ai"
    assert report.signals
    assert report.usage.cost_usd <= settings.max_cost_usd + 0.02
    for sig in report.signals:
        assert all(report.posting.text_of(i) for i in sig.sent_ids)
