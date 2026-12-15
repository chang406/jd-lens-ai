"""공고 페이지 전체 복붙 정제 (A34·A35): 규칙 범위, 가벼운 가림, AI 범위 검사와 폴백."""
from __future__ import annotations

import json
from pathlib import Path

from jdlens import pipeline
from jdlens.ai import enrich
from jdlens.ai.provider import ReplayProvider
from jdlens.intake.capture import (
    NAME_MASK,
    Bounds,
    LineRange,
    apply_bounds,
    check_bounds,
    engine_bounds,
    mask_light,
    needs_trim,
    number_lines,
)

FIX = Path(__file__).parent / "fixtures"
PAGE = (FIX / "capture_synthetic_page.txt").read_text(encoding="utf-8")
BOARD = (FIX / "capture_synthetic_board.txt").read_text(encoding="utf-8")
CLEAN = (FIX / "posting_synthetic_a.txt").read_text(encoding="utf-8")


def _lines(text: str):
    return number_lines(mask_light(text)[0])


def _no(lines, startswith: str) -> int:
    return next(ln.no for ln in lines if ln.text.startswith(startswith))


# ---------------------------------------------------------------- 가림


def test_mask_light_hides_name_before_honorific_and_contacts():
    out, n = mask_light("김가명님을 위한 추천 포지션\nJane Doe님의 맞춤 공고\n문의 help@example.com 010-1234-5678")
    assert "김가명" not in out and "Jane Doe" not in out
    assert out.count(NAME_MASK) == 2
    assert "help@example.com" not in out and "1234-5678" not in out
    assert n == 4


def test_mask_light_keeps_ordinary_sentences():
    text = "고객님과 함께 성장합니다. 팀장님이 직접 온보딩합니다. 고객님의 문제를 풉니다."
    assert mask_light(text)[0] == text  # 호칭 뒤 '을 위한/의/께/맞춤'이 아니면 그대로


# ---------------------------------------------------------------- 규칙 범위


def test_engine_bounds_cuts_menu_and_recommendations():
    lines = _lines(PAGE)
    b = engine_bounds(lines)
    assert check_bounds(lines, b) is None
    cap = apply_bounds(lines, b)
    assert cap.body.startswith("포지션 상세")
    assert "주요업무" in cap.body and "우대사항" in cap.body and "상시채용" in cap.body
    for noise in ("이력서", "백엔드 개발자", "합격보상금", "추천 포지션", "이용약관", "투자 유치"):
        assert noise not in cap.body, noise
    assert cap.dropped_lines > 0 and cap.body_lines + cap.dropped_lines == len(lines)


def test_engine_bounds_on_other_board_layout():
    lines = _lines(BOARD)
    cap = apply_bounds(lines, engine_bounds(lines))
    assert "담당업무" in cap.body and "서류전형" in cap.body
    assert "데이터 분석가" not in cap.body and "로그인" not in cap.body


def test_clean_paste_needs_no_trim():
    lines = _lines(CLEAN)
    b = engine_bounds(lines)
    assert not needs_trim(lines, b)
    assert apply_bounds(lines, b).dropped_lines == 0


def test_no_heading_keeps_everything():
    lines = _lines("그냥 한 줄 소개\n두 번째 줄")
    b = engine_bounds(lines)
    assert b.body == [LineRange(start=1, end=2)]
    assert check_bounds(lines, b) is not None  # 제목이 없으니 검사에서는 걸린다 → 파이프라인이 전체를 쓴다


# ---------------------------------------------------------------- 범위 검사


def test_check_bounds_rejects_bad_ranges():
    lines = _lines(PAGE)
    last = len(lines)
    assert check_bounds(lines, Bounds()) is not None
    assert check_bounds(lines, Bounds(body=[LineRange(start=0, end=5)])) is not None
    assert check_bounds(lines, Bounds(body=[LineRange(start=5, end=last + 1)])) is not None
    assert check_bounds(lines, Bounds(body=[LineRange(start=10, end=20), LineRange(start=15, end=30)])) is not None
    menu_only = Bounds(body=[LineRange(start=1, end=5)])
    assert check_bounds(lines, menu_only) is not None  # 짧고 제목 없음


def test_apply_bounds_copies_original_lines_only():
    lines = _lines(PAGE)
    b = Bounds(
        body=[LineRange(start=_no(lines, "포지션 상세"), end=_no(lines, "• 장애 회고"))],
        highlights=[LineRange(start=_no(lines, "투자 유치"), end=_no(lines, "26년 누적"))],
        title_line=_no(lines, "ML 플랫폼"),
    )
    cap = apply_bounds(lines, b, by="ai")
    originals = {ln.text for ln in lines}
    assert all(line in originals for line in cap.body.split("\n"))
    assert cap.highlights == ["투자 유치", "26년 누적 투자 300억"]
    assert cap.title == "ML 플랫폼 엔지니어"
    assert cap.trimmed_by == "ai"


# ---------------------------------------------------------------- AI 범위와 폴백


def _ai_bounds(lines) -> dict:
    return {
        "body": [{"start": _no(lines, "포지션 상세"), "end": _no(lines, "서울 강남구 테헤란로")}],
        "highlights": [{"start": _no(lines, "투자 유치"), "end": _no(lines, "26년 누적")}],
        "tags": [{"start": _no(lines, "유연근무"), "end": _no(lines, "재택근무")}],
        "title_line": _no(lines, "ML 플랫폼"),
        "company_line": None,
    }


def test_intake_paste_uses_ai_ranges_and_never_sends_names():
    lines = _lines(PAGE)
    prov = ReplayProvider({"trim_posting": _ai_bounds(lines)})
    posting, notices = pipeline.intake_paste(PAGE, prov)
    assert prov.tasks_called() == ["trim_posting"]
    assert "김가명" not in prov.calls[0]["user"]  # 이름은 LLM에 보내기 전에 가린다 (A35)
    assert posting.meta is not None and posting.meta.trimmed_by == "ai"
    assert posting.meta.highlights == ["투자 유치", "26년 누적 투자 300억"]
    assert posting.title == "ML 플랫폼 엔지니어"
    texts = " ".join(s.text for s in posting.sentences)
    assert "GPU 클러스터" in texts and "백엔드 개발자" not in texts and "김가명" not in texts
    assert any("줄을 빼고" in n for n in notices)


def test_intake_paste_falls_back_to_engine_on_bad_ai_ranges():
    prov = ReplayProvider({"trim_posting": {"body": [{"start": 1, "end": 4}]}})  # 메뉴만 고름
    posting, notices = pipeline.intake_paste(PAGE, prov)
    assert posting.meta is not None and posting.meta.trimmed_by == "engine"
    assert any("공고 본문 고르기" in n for n in notices)
    assert "GPU 클러스터" in " ".join(s.text for s in posting.sentences)


def test_intake_paste_falls_back_on_provider_error():
    prov = ReplayProvider({"trim_posting": {"__error__": "boom"}})
    posting, _ = pipeline.intake_paste(PAGE, prov)
    assert posting.meta.trimmed_by == "engine"
    assert "백엔드 개발자" not in " ".join(s.text for s in posting.sentences)


def test_intake_paste_skips_ai_for_clean_text():
    prov = ReplayProvider({})
    made = []
    posting, notices = pipeline.intake_paste(CLEAN, provider_factory=lambda: made.append(1) or prov)
    assert made == [] and prov.calls == []  # 깨끗한 글은 공급자를 만들지도 않는다
    assert notices == []
    assert posting.meta.dropped_lines == 0


def test_intake_paste_basic_mode_uses_engine():
    posting, notices = pipeline.intake_paste(PAGE)
    assert posting.meta.trimmed_by == "engine"
    assert "김가명" not in json.dumps(posting.model_dump(mode="json"), ensure_ascii=False)


def test_trim_prompt_marks_hints():
    lines = _lines(PAGE)
    block = enrich._capture_block(lines)
    assert "{추천표지}" in block and "{반복}" in block and "{제목:주요 업무}" in block


def test_ai_overlapping_body_ranges_are_merged():
    lines = _lines(PAGE)
    resp = _ai_bounds(lines)
    a, b = resp["body"][0]["start"], resp["body"][0]["end"]
    resp["body"] = [{"start": a, "end": a + 5}, {"start": a + 3, "end": b}]  # 겹침
    posting, notices = pipeline.intake_paste(PAGE, ReplayProvider({"trim_posting": resp}))
    assert posting.meta.trimmed_by == "ai"
    assert not any("공고 본문 고르기" in n for n in notices)


def test_ai_bad_tags_drop_only_tags():
    lines = _lines(PAGE)
    resp = _ai_bounds(lines)
    resp["tags"] = [{"start": 5, "end": len(lines) + 10}]  # 글 밖
    resp["company_line"] = 9999
    posting, notices = pipeline.intake_paste(PAGE, ReplayProvider({"trim_posting": resp}))
    assert posting.meta.trimmed_by == "ai"
    assert posting.meta.tags == [] and posting.meta.highlights  # 태그만 버림
    assert posting.title == "ML 플랫폼 엔지니어"
    assert any("태그·회사 줄" in n for n in notices)


def test_ai_bad_body_range_names_the_field():
    lines = _lines(PAGE)
    resp = _ai_bounds(lines)
    resp["body"] = [{"start": 3, "end": len(lines) + 1}]
    posting, notices = pipeline.intake_paste(PAGE, ReplayProvider({"trim_posting": resp}))
    assert posting.meta.trimmed_by == "engine"
    assert any("본문 줄 범위가 맞지 않습니다" in n for n in notices)


# ---------------------------------------------------------------- A37 다른 사이트 형식


def test_normalize_paste_invisible_chars_and_tabs():
    from jdlens.intake.capture import normalize_paste

    out = normalize_paste("주요​업무\n모집직무\t채용구분\nPython 경험﻿")
    assert out == "주요업무\n모집직무\n채용구분\nPython 경험"


def test_tabbed_table_heading_is_recognized():
    text = "포지션 소개\n모집직무\t직무내용\t근무지\nAI 엔지니어\n직무내용\nㆍLLM 기반 자동화 도구를 개발합니다\n자격요건\nㆍPython 경험\n" + "ㆍ기타 안내 문장입니다 " * 10
    posting, _ = pipeline.intake_paste(text.replace("직무내용\nㆍ", "직무​내용\nㆍ"))
    assert any(s.section == "duties" for s in posting.sentences)


def test_friendly_headings():
    from jdlens.intake.posting import _heading_of

    assert _heading_of("이런 업무를 하시게 돼요!")[0] == "duties"
    assert _heading_of("이런 경험을 가지신 분을 찾고 있어요!")[0] == "required"
    assert _heading_of("이런 경험이 있다면 더욱 좋아요!")[0] == "preferred"
    assert _heading_of("우리팀을 소개해요!")[0] == "intro"
    assert _heading_of("이런 제품을 만들어요") is None  # 핵심 단어가 없으면 제목이 아니다
    assert _heading_of("이런 업무를 하시게 되며, 고객사 폐쇄망 환경에 서비스를 배포하는 일을 맡습니다") is None  # 길면 문장


def test_hint_when_body_missing_from_copy():
    """본문이 iframe·이미지라 전체 복사에 안 담기면 요약 칸만 온다 → 다시 복사하라는 한 줄 안내."""
    shell = "\n".join([
        "로그인", "채용정보", "채용정보", "채용정보", "[예시회사] AI 엔지니어 채용",
        "지원자격", "경력", "3년 이상", "학력", "대졸 이상", "근무지역", "서울 강남구", "마감일", "2027.01.15",
        "상세요강", "본 기업은 구직자의 개인정보를 보호합니다.",
        "이 기업의 다른 공고 (3건)", "데이터 분석가", "백엔드 개발자",
    ])
    _, notices = pipeline.intake_paste(shell)
    assert any("Ctrl+A" in n and "이미지" in n for n in notices)
    _, ok = pipeline.intake_paste(PAGE)
    assert not any("찾지 못했어요" in n for n in ok)


def test_hint_when_only_summary_fields_look_like_requirements():
    """요약 칸("지원자격 / 경력 / 5년 이상 …")만 자격 요건으로 잡혀도 본문이 빠진 복사로 본다."""
    shell = "\n".join([
        "채용정보", "채용정보", "채용정보", "[예시회사] ML 엔지니어",
        "지원자격", "경력", "5년 이상", "학력", "대졸 이상", "스킬", "Python", "우대", "석사",
        "근무지역", "서울", "마감일", "2027.01.15", "회사소개 내용이 이어지는 긴 문장입니다. 저희는 데이터로 일합니다. " * 3,
        "이 기업의 다른 공고 (3건)", "데이터 분석가",
    ])
    _, notices = pipeline.intake_paste(shell)
    assert any("찾지 못했어요" in n for n in notices)
