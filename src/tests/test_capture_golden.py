"""T4b 골든 공고 '복붙판' 회귀 (A34): 깨끗한 골든 원문에 합성 메뉴·추천 공고·푸터를 씌워도
정제 후 문장이 원문만 넣었을 때와 같아야 한다. 골든 원문은 저장소 밖에 있어 없으면 건너뛴다 (CLAUDE.md §5)."""
from __future__ import annotations

import pytest

from jdlens import pipeline
from jdlens.eval.golden import default_golden_dir, load_golden, load_raw
from jdlens.intake.posting import parse_posting

GOLDEN = default_golden_dir()
pytestmark = pytest.mark.skipif(not (GOLDEN / "golden_labels.json").exists(), reason="골든 원문 없음 (저장소 밖)")

HEADER = "\n".join([
    "채용", "이력서", "커뮤니티", "더보기", "기업 서비스",
    "예시회사∙서울 강남구∙경력 3년 이상", "예시 직무 엔지니어",
    "투자 유치", "누적 투자 100억", "합격보상", "지원자, 추천인 각 현금 50만원",
])
CARD = ["합격보상금 100만원", "예시 직무 {i}", "예시 직무 {i}", "예시회사{i}"]
FOOTER = "\n".join(
    ["팔로우", "지원하기", "김가명님을 위한 추천 포지션"]
    + [line.format(i=i) for i in range(20) for line in CARD]
    + ["더 많은 포지션을 찾아 볼까요?", "탐색하기", "고객센터", "이용약관", "© 2026 Example Inc."]
)


def _keys() -> list[str]:
    return sorted(load_golden(GOLDEN)) if (GOLDEN / "golden_labels.json").exists() else []


@pytest.mark.parametrize("key", _keys())
def test_noisy_golden_paste_keeps_same_sentences(key):
    raw = load_raw(GOLDEN, key)
    want = [s.text for s in parse_posting(raw).sentences]
    posting, _ = pipeline.intake_paste(f"{HEADER}\n{raw}\n{FOOTER}")  # 기본 모드: 규칙만
    got = [s.text for s in posting.sentences]
    assert got == want, f"{key}: 빠진 문장 {[t for t in want if t not in got][:3]}, 섞인 문장 {[t for t in got if t not in want][:3]}"
