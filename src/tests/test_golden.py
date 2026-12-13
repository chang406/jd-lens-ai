"""골든 공고 테스트 (DECISION D27, D18).

공고 원문은 저장소에 커밋하지 않는다(CLAUDE.md §6). 정답 파일이 없으면 건너뛴다.
위치: 환경 변수 JDLENS_GOLDEN_DIR, 없으면 저장소 옆 ../golden-postings
"""
import json
import os
from pathlib import Path

import pytest

from jdlens.models import Posting, Sentence, SignalCandidate
from jdlens.tools.baseline import compare_with_baseline, score_signals

REPO = Path(__file__).resolve().parents[2]
GOLDEN_DIR = Path(os.environ.get("JDLENS_GOLDEN_DIR", REPO.parent / "golden-postings"))
LABELS = GOLDEN_DIR / "golden_labels.json"

pytestmark = pytest.mark.skipif(not LABELS.exists(), reason="골든 공고 정답 파일이 없습니다 (D27)")

# 기준선 회귀 방지선. 2026-12-13 측정값: 공통 0.95, 고유 0.82 (D18)
MIN_COMMON_RECALL = 0.90
MIN_UNIQUE_RECALL = 0.78


@pytest.fixture(scope="module")
def golden() -> dict[str, list[dict]]:
    return json.loads(LABELS.read_text(encoding="utf-8"))["postings"]


def _sentences(rows: list[dict]) -> list[Sentence]:
    return [Sentence(sent_id=r["sent_id"], section=r["section"], text=r["text"]) for r in rows]


def _matches(rows, baseline):
    return {m.sent_id: m for m in compare_with_baseline(_sentences(rows), baseline)}


def test_upstage_python_is_common(golden, baseline):
    assert _matches(golden["upstage_329604"], baseline)["required-1"].common


def test_upstage_automation_loop_is_strong(golden, baseline):
    rows = golden["upstage_329604"]
    assert not _matches(rows, baseline)["intro-18"].common
    posting = Posting(url=None, fetched_at="2026-12-13T00:00:00", text="", sentences=_sentences(rows))
    candidate = SignalCandidate(
        signal_id="S1", name="해결→자동화→표준화→제품 개선", sent_ids=["intro-18", "intro-19", "duties-1"], quote="q"
    )
    assert score_signals([candidate], posting, baseline)[0].level == "strong"


def test_baseline_agrees_with_golden_labels(golden, baseline):
    hits = {"common": [0, 0], "unique": [0, 0]}
    for rows in golden.values():
        matches = _matches(rows, baseline)
        for row in rows:
            if row["label"] in hits:
                code = "common" if matches[row["sent_id"]].common else "unique"
                hits[row["label"]][0] += code == row["label"]
                hits[row["label"]][1] += 1
    common_recall = hits["common"][0] / hits["common"][1]
    unique_recall = hits["unique"][0] / hits["unique"][1]
    assert common_recall >= MIN_COMMON_RECALL, f"공통 재현율 {common_recall:.2f}"
    assert unique_recall >= MIN_UNIQUE_RECALL, f"고유 재현율 {unique_recall:.2f}"
