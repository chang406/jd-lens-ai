"""직무 고르기 (A62): 공고 제목을 보고 직무 기준선을 고른다.

규칙은 직무 일반 용어만 쓴다. 특정 회사·공고에 맞춘 말을 넣지 않는다 (CLAUDE.md §5).
위에서부터 처음 맞는 직무를 고른다. 겹치는 제목(예: "백엔드(MLOps)")은 더 좁은 직무가 이긴다.
맞는 직무가 없으면 기본 기준선(ai_infra)을 쓴다.
"""
from __future__ import annotations

import re

from jdlens.engine.baseline import Baseline, load_baseline
from jdlens.models import Posting

DEFAULT_ROLE = "ai_infra"
_MAX_TITLE = 300
_MAX_FIRST_LINE = 80  # 제목이 없을 때 첫 줄을 제목으로 볼 최대 길이

# (직무 이름, 기준선 이름, 제목 정규식). 정규식은 소문자 제목에 적용한다.
ROLES: list[tuple[str, str, re.Pattern[str]]] = [
    ("ai_infra", "ai_infra", re.compile(
        r"\b(?:mlops|llmops|ml\s?ops|llm\s?ops|ml\s?(?:platform|infra)|ai\s?(?:platform|infra))|"
        r"\b(?:ai|ml|gpu|llm)\s?(?:\S+\s){0,2}인프라|인프라\s?(?:\S+\s){0,2}(?:ai|ml|gpu|llm)|"
        r"\b(?:ai|ml)\s?플랫폼|모델\s?서빙|model\s?serving|(?:inference|serving)\s?(?:engineer|platform)|"
        r"\bgpu\s?(?:cluster|클러스터)")),
    # 모델을 만드는 쪽. 따로 센 통계 기준선이 AI 인프라 기준선보다 낫지 않아 같은 기준선을 쓴다.
    ("ml_eng", "ai_infra", re.compile(
        r"\bml\s?engineer|machine\s?learning\s?engineer|머신\s?러닝\s?엔지니어|\bml\s?엔지니어|"
        r"\bai\s?/\s?ml\s?(?:engineer|엔지니어)")),
    ("data_eng", "data_eng", re.compile(
        r"데이터\s?엔지니어|data\s?engineer|데이터\s?플랫폼|data\s?platform|데이터\s?파이프라인|"
        r"data\s?pipeline|\betl\b|빅\s?데이터\s?(?:개발|엔지니어)")),
    ("frontend", "frontend", re.compile(
        r"프론트\s?엔드|프런트\s?엔드|front[\s-]?end|웹\s?프론트|react\s?(?:개발|developer|engineer)")),
    ("backend", "backend", re.compile(
        r"백\s?엔드|back[\s-]?end|서버\s?(?:개발|엔지니어)|server\s?(?:developer|engineer)|"
        r"\b(?:java|spring|node\.?js|go|kotlin|python)\s?(?:백엔드|서버|개발자)")),
    ("pm", "pm", re.compile(
        r"프로덕트\s?(?:매니저|오너)|product\s?(?:manager|owner)|서비스\s?기획|\bpm\b|\bpo\b|"
        r"프로덕트\s?기획|제품\s?기획")),
]

# 여러 직무를 한데 묶은 제목, 다른 뜻의 PM
_EXCLUDE = re.compile(r"(?:project|program)\s?manager|프로젝트\s?매니저|풀\s?스택|full[\s-]?stack")


def role_of(title: str | None) -> str | None:
    """제목에 맞는 직무 이름. 없거나 제외 대상이면 None."""
    if not title:
        return None
    t = re.sub(r"\s+", " ", title[:_MAX_TITLE]).lower()
    if _EXCLUDE.search(t):
        return None
    for name, _, rx in ROLES:
        if rx.search(t):
            return name
    return None


def posting_role(posting: Posting) -> str | None:
    """공고 제목, 없으면 짧은 첫 줄로 직무를 고른다."""
    role = role_of(posting.title)
    if role or posting.title:
        return role
    if posting.sentences and len(posting.sentences[0].text) <= _MAX_FIRST_LINE:
        return role_of(posting.sentences[0].text)
    return None


def baseline_name(role: str | None) -> str:
    for name, bl, _ in ROLES:
        if name == role:
            return bl
    return DEFAULT_ROLE


def baseline_for(posting: Posting) -> Baseline:
    """공고에 맞는 직무 기준선. 직무를 모르면 기본 기준선."""
    return load_baseline(baseline_name(posting_role(posting)))
