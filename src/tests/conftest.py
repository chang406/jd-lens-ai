from datetime import date, datetime
from pathlib import Path

import pytest

from jdlens.models import MaterialLine, PageContent, Posting, Signal, VerifyContext
from jdlens.tools.baseline import compare_with_baseline, load_baseline
from jdlens.tools.posting import build_posting

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 13, 10, 0)
TODAY = date(2026, 12, 13)
NEWS_URL = "https://news.example.com/hanbit-series-b"


def read_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture
def baseline():
    return load_baseline()


@pytest.fixture
def posting() -> Posting:
    return build_posting(read_fixture("posting_synthetic_a.txt"), None, NOW)


@pytest.fixture
def ctx(posting, baseline) -> VerifyContext:
    matches = compare_with_baseline(posting.sentences, baseline)
    page = PageContent(
        url=NEWS_URL,
        text="한빛AI는 시리즈 B 투자를 유치하고 추론 플랫폼 인력을 두 배로 늘린다고 밝혔다.",
        published_at=date(2026, 10, 1),
        fetched_at=NOW,
    )
    materials = [
        MaterialLine(line_id=1, text="사내 GPU 서버 4대 운영, 배포 스크립트 작성"),
        MaterialLine(line_id=2, text="장애 발생 시 수동으로 재시작하던 작업을 Python으로 자동화"),
    ]
    return VerifyContext(
        posting_text=posting.text,
        pages={NEWS_URL: page},
        materials=materials,
        common_sent_ids={m.sent_id for m in matches if m.common},
        prep_weeks=2,
        today=TODAY,
    )


@pytest.fixture
def strong_signal() -> Signal:
    return Signal(
        signal_id="S1",
        name="해결→자동화→표준화→제품 개선",
        sent_ids=["duties-2", "preferred-1"],
        quote="자동화 스크립트로 만들어 표준화한 뒤 제품 개선으로 연결",
        score=9,
        level="strong",
    )
