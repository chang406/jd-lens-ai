"""직무 고르기 (A62): 공고 제목으로 직무 기준선을 고른다."""
from __future__ import annotations

import pytest

from jdlens.engine.baseline import load_baseline
from jdlens.engine.role import ROLES, baseline_for, baseline_name, posting_role, role_of
from jdlens.models import Posting, Sentence


def _posting(title: str | None, first: str = "회사 소개") -> Posting:
    return Posting(title=title, sentences=[Sentence(sent_id="intro-1", section="intro", text=first)])


@pytest.mark.parametrize(
    "title, role",
    [
        ("MLOps Engineer", "ai_infra"),
        ("LLM 추론 인프라 엔지니어", "ai_infra"),
        ("Machine Learning Engineer", "ml_eng"),
        ("데이터 엔지니어 (3년 이상)", "data_eng"),
        ("웹 프론트엔드 개발자", "frontend"),
        ("Backend Engineer (Platform)", "backend"),
        ("서버 개발자", "backend"),
        ("백엔드 개발자 (MLOps)", "ai_infra"),  # 더 좁은 직무가 이긴다
        ("Product Owner", "pm"),
        ("서비스 기획자", "pm"),
    ],
)
def test_role_of(title, role):
    assert role_of(title) == role


@pytest.mark.parametrize("title", [None, "", "디자이너", "IT Project Manager", "풀스택 개발자", "Full-Stack Engineer"])
def test_role_of_unknown(title):
    assert role_of(title) is None


def test_every_role_has_baseline_file():
    for _, bl, _ in ROLES:
        assert load_baseline(bl).common_items


def test_unknown_role_uses_default_baseline():
    assert baseline_name(None) == "ai_infra"
    assert baseline_for(_posting("디자이너")).name == load_baseline("ai_infra").name


def test_baseline_for_picks_role_baseline():
    assert baseline_for(_posting("Backend Engineer")).name == "backend"
    assert baseline_for(_posting("ML Engineer")).name == load_baseline("ai_infra").name


def test_first_line_used_only_without_title():
    assert posting_role(_posting(None, "프론트엔드 개발자")) == "frontend"
    # 제목이 있으면 첫 줄은 보지 않는다
    assert posting_role(_posting("디자이너", "프론트엔드 개발자")) is None
    # 긴 첫 줄은 제목으로 보지 않는다
    long = "저희는 백엔드 개발자와 함께 " + "사용자 경험을 설계하는 일을 합니다. " * 4
    assert posting_role(_posting(None, long)) is None


def test_long_title_is_cut():
    assert role_of("가" * 10_000 + " 백엔드") is None
