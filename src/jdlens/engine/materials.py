"""F4 내 자료: 연락처 가림 + 줄 번호 (메모리에서만 처리)."""
from __future__ import annotations

import re

from jdlens.models import MaterialLine, Materials

MAX_CHARS = 50_000
EMAIL_MASK = "[이메일]"
PHONE_MASK = "[전화번호]"

# 로컬 부분 64자, 도메인 라벨 63자 상한 (RFC 5321/1035). 상한이 없으면 '@' 없는 긴 영문 줄에서
# 시작 위치마다 줄 끝까지 훑어 시간이 제곱으로 는다.
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9\-]{1,63}(?:\.[A-Za-z0-9\-]{1,63}){1,10}")
_PFX = r"(?:\+82[\s\-.]?0?|0)"
_PHONE_RE = re.compile(
    r"(?<![\w+])(?:"
    + _PFX + r"1[016789][\s\-.]?\d{3,4}[\s\-.]?\d{4}"  # 휴대전화
    + r"|" + _PFX + r"(?:2|[3-6][1-5]|70|80)[\s\-.]\d{3,4}[\s\-.]\d{4}"  # 지역·인터넷 번호(구분자)
    + r"|0(?:2|[3-6][1-5]|70)\d{7,8}"  # 구분자 없는 유선
    + r")(?![\w])"
)


# 근거가 못 되는 줄 (A47): 소제목("해결 과정")이나 연락처·링크("GITHUB", "github.com/…")뿐인 줄.
# 줄의 낱말이 **모두** 아래 이름표 낱말일 때만 뺀다. 기술명이 하나라도 있으면("Git, GitHub") 근거로 둔다.
_URL_RE = re.compile(r"(?:https?://\S{1,500}|(?:www\.)?[A-Za-z0-9\-]{1,63}(?:\.[A-Za-z0-9\-]{1,63}){0,4}"
                     r"\.(?:com|io|dev|net|org|me|kr|app|site|page|so|ai)(?:/\S{0,500})?)(?![A-Za-z0-9.])")
_LABEL_WORDS = frozenset(
    "문제 원인 해결 과정 방법 방안 배경 상황 목표 목적 결과 성과 역할 담당 업무 내용 개요 소개 요약 설명 특징 회고 배운 점 "
    "핵심 주요 기능 기술 스택 사용 도구 프로젝트 경력 경험 학력 교육 수상 자격증 활동 대외 이력 기간 인원 팀 구성 구조 아키텍처 링크 "
    "자기소개 이력서 포트폴리오 연락처 이메일 전화번호 전화 블로그 깃허브 깃헙 노션 "
    "problem cause solution process background goal result results role overview summary about project projects "
    "experience education skills skill stack tech contact email phone link links portfolio resume blog github gitlab "
    "notion linkedin velog tistory".split()
)


def is_label_line(text: str) -> bool:
    """소제목·연락처·링크뿐이라 '무엇을 했다'는 근거가 될 수 없는 줄인가."""
    body = _URL_RE.sub(" ", text[:600].replace(EMAIL_MASK, " ").replace(PHONE_MASK, " "))
    words = re.findall(r"[A-Za-z0-9가-힣+#]+", body.lower())
    return all(w in _LABEL_WORDS or w.isdigit() for w in words)


def mask_text(s: str) -> tuple[str, int]:
    s, n1 = _EMAIL_RE.subn(EMAIL_MASK, s)
    s, n2 = _PHONE_RE.subn(PHONE_MASK, s)
    return s, n1 + n2


def load_materials(text: str) -> Materials:
    text = text[:MAX_CHARS]
    lines: list[MaterialLine] = []
    masked = 0
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.strip()
        if not line:
            continue
        line, n = mask_text(line)
        masked += n
        lines.append(MaterialLine(line_id=len(lines) + 1, text=line))
    return Materials(lines=lines, masked_count=masked)


def join_materials(items: list[tuple[str, str]]) -> str:
    return "\n".join(f"[자료: {name}]\n{body.strip()}\n" for name, body in items).strip("\n")
