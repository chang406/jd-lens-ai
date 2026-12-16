"""저장소 밖 자료 폴더 (A52). 공고 원문·라벨·실측 원자료는 공개 저장소에 두지 않는다.

찾는 순서: 환경 변수 JDLENS_DATA_DIR → 저장소 옆의 jd-lens-data. 폴더가 없어도 된다: 쓰는 쪽이 건너뛴다.
앱(web, pipeline)은 이 폴더를 쓰지 않는다. 평가와 테스트만 쓴다.

    golden/        골든 공고 원문과 라벨      samples/   실제 페이지 복붙
    measurements/  실측 원자료                private_terms.txt  공개 파일에 나오면 안 되는 낱말
"""
from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]


def data_dir() -> Path:
    raw = os.environ.get("JDLENS_DATA_DIR", "").strip()
    return Path(raw).expanduser() if raw else REPO_ROOT.parent / "jd-lens-data"


def golden_dir() -> Path:
    raw = os.environ.get("JDLENS_GOLDEN_DIR", "").strip()
    return Path(raw).expanduser() if raw else data_dir() / "golden"


def samples_dir() -> Path:
    return data_dir() / "samples"


def measurements_dir() -> Path:
    return data_dir() / "measurements"
