"""첫 화면에 인용한 샘플 문장을 실제 분석 결과와 대조한다."""
from __future__ import annotations

from datetime import date
from pathlib import Path

from bs4 import BeautifulSoup

from jdlens.pipeline import analyze_text
from jdlens.web import app as web_app

STATIC = Path(web_app.__file__).parent / "static"
PAGE = BeautifulSoup((STATIC / "index.html").read_text(encoding="utf-8"), "html.parser")
HERO = PAGE.select_one("#landing")
DEMO = PAGE.select_one("#demo-posting").string.strip()


def _run():
    return analyze_text(DEMO, today=date(2026, 12, 16))


def test_the_marked_sample_line_is_the_signal():
    r = _run()
    cls = {r.posting.text_of(j.sent_id): j.cls for j in r.judgements}
    hit = HERO.select_one("figure mark").get_text()
    other_lines = [line[2:] for line in DEMO.splitlines() if line.startswith("- ") and line[2:] != hit]
    assert [line.get_text() for line in HERO.select(".preview-source li")] == [hit, *other_lines]
    assert other_lines and all(cls[line] == "common" for line in other_lines)
    assert cls[hit] == "unique"
    assert [[r.posting.text_of(i) for i in s.sent_ids] for s in r.signals] == [[hit]]


def test_sample_returns_the_guide_and_proposals():
    report = _run()
    sig = report.signals[0]
    assert sig.meaning and "직접 이끈 경험" in sig.action and "'내가 내린 결정' 중심으로 정리하세요" in sig.action
    assert report.proposals


def test_sample_preview_is_scoped_to_the_landing_section():
    assert HERO.select_one("figure .preview-document") is not None
    assert PAGE.select_one("#results .preview-document") is None


def test_landing_omits_the_job_scope_notice():
    assert "AI 인프라" not in HERO.get_text()
