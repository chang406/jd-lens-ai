"""메인 화면 그림이 실제 시스템과 같은 말을 하는지 (DECISION A43). 그림 속 공고를 분석기에 그대로 돌린다."""
from __future__ import annotations

from datetime import date
from pathlib import Path

from bs4 import BeautifulSoup

from jdlens.pipeline import analyze_text
from jdlens.web import app as web_app

HERO = BeautifulSoup((Path(web_app.__file__).parent / "static" / "index.html").read_text(encoding="utf-8"),
                     "html.parser").select_one(".hero")


def _line(p) -> str:
    return p.get_text().strip().lstrip("· ")


def _run():
    rows = HERO.select(".paper > p:not(.memo)")
    text = "\n".join(_line(p) if "paper-head" in p["class"] else "- " + _line(p) for p in rows)
    return analyze_text(text, today=date(2026, 12, 16))


def test_crossed_out_lines_are_common_and_marked_line_is_the_signal():
    r = _run()
    cls = {r.posting.text_of(j.sent_id): j.cls for j in r.judgements}
    cut, hit = [_line(p) for p in HERO.select(".paper .cut")], _line(HERO.select_one(".paper .hit"))
    assert cut and all(cls[t] == "common" for t in cut)
    assert cls[hit] == "unique"
    assert [[r.posting.text_of(i) for i in s.sent_ids] for s in r.signals] == [[hit]]
    # 돋보기는 그 문장을 확대한 것이다
    assert " ".join(m.get_text() for m in HERO.select(".loupe mark")) in hit


def test_guide_memo_comes_from_the_real_guide():
    sig = _run().signals[0]
    assert sig.meaning and "직접 이끈 경험" in sig.action and "'내가 내린 결정' 중심으로 정리하세요" in sig.action
    memo = HERO.select_one(".memo").get_text(" ")
    assert "직접 이끈 경험" in memo and "‘내가 내린 결정’ 중심으로 정리하세요" in memo
    assert _run().proposals  # "포트폴리오 제안으로 이어 드려요"


def test_copy_example_is_the_first_crossed_out_line():
    assert _line(HERO.select_one(".paper .cut")) in HERO.select_one(".hero-points").get_text()


def test_hero_states_job_scope_while_there_is_one_baseline():
    """기준선이 하나뿐인 동안은 어느 직무에 맞는지 화면에 적는다. 기준선을 더하면 문구와 이 테스트를 함께 고친다."""
    baselines = [p.name for p in (Path(web_app.__file__).parents[1] / "data" / "baselines").glob("*.yaml")]
    assert baselines == ["ai_infra.yaml"]
    assert "AI 인프라 직무 공고에 가장 잘 맞아요" in HERO.select_one(".disclaimer").get_text()
