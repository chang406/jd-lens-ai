"""실제 API로 붙여넣은 페이지의 공고 본문 범위 고르기 (A34). 기본 실행에서는 빠진다.

비용이 들므로 사용자 승인 후에만 돌린다 (공고 1건에 1센트 미만):
    pytest -m e2e src/tests/test_e2e_trim.py -s
키(ANTHROPIC_API_KEY) 또는 `ant auth login` 프로필(JDLENS_USE_CLI_PROFILE=true)이 있어야 한다.
`local_samples/*.txt`(저장소 밖으로 내보내지 않는 실제 복붙, 커밋 금지)가 있으면 그것도 돌린다.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from jdlens import pipeline
from jdlens.ai.provider import make_provider
from jdlens.config import get_settings

pytestmark = pytest.mark.e2e

ROOT = Path(__file__).resolve().parents[2]
FIX = Path(__file__).parent / "fixtures"
SAMPLES = sorted((ROOT / "local_samples").glob("*.txt"))
NOISE = ("추천 포지션", "합격보상금", "더 많은 포지션", "이용약관", "같은 업종 포지션")


def _trimmer():
    s = get_settings()
    if not s.ai_enabled:
        pytest.skip("AI 모드가 꺼져 있음 (키 또는 CLI 프로필 필요)")
    return make_provider(s.model_copy(update={"model": s.trim_model}))


def _check(text: str, name: str) -> None:
    prov = _trimmer()
    posting, notices = pipeline.intake_paste(text, prov)
    meta = posting.meta
    body = " ".join(s.text for s in posting.sentences)
    cost = prov.usage.cost_usd if hasattr(prov.usage, "cost_usd") else None
    # 원문은 찍지 않는다: 줄 수·섹션·비용만
    secs = sorted({s.section for s in posting.sentences})
    print(f"\n[{name}] by={meta.trimmed_by} body={meta.body_lines} dropped={meta.dropped_lines} "
          f"highlights={len(meta.highlights)} tags={len(meta.tags)} title={'Y' if posting.title else 'N'} "
          f"company={'Y' if meta.company else 'N'} sections={secs} cost={cost} notices={notices}")
    assert meta.trimmed_by == "ai", notices
    assert {"duties", "required"} <= set(secs)
    assert not any(n in body for n in NOISE)
    assert "[이름]" not in body


def test_trim_synthetic_page():
    _check((FIX / "capture_synthetic_page.txt").read_text(encoding="utf-8"), "synthetic")


@pytest.mark.skipif(not SAMPLES, reason="local_samples 없음")
@pytest.mark.parametrize("path", SAMPLES, ids=[p.stem for p in SAMPLES])
def test_trim_local_samples(path):
    _check(path.read_text(encoding="utf-8"), path.stem)
