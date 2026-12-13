"""채용 사이트 페이지 읽기 (DECISION A20): 페이지 속 공고 데이터, 사이트 문구 거르기, 연구 실적 걸림 조건."""
from __future__ import annotations

import json

from jdlens.engine.gates import find_gates
from jdlens.intake.fetch import html_to_text
from jdlens.intake.posting import is_site_chrome, parse_posting

# 원티드 형태를 흉내 낸 가짜 페이지 (실제 공고 문장이 아니다)
NEXT_DATA = {
    "props": {"pageProps": {"initialData": {
        "position": "평가 연구 엔지니어",
        "intro": "가상회사는 모델 평가 도구를 만듭니다.",
        "main_tasks": "• 평가 프레임워크 개발\n• 벤치마크 설계",
        "requirements": "• 관련 국제 학회 논문 게재 경험\n• 또는 오픈소스 평가 도구 기여 경험",
        "preferred_points": "• 다국어 평가 경험",
        "benefits": "• 유연 근무",
    }}}
}
PAGE = f"""<html><head><title>가상회사 채용</title></head><body>
<main><h2>자격요건</h2><p>관련 국제 학회 논문 게재 경험</p><button>상세 정보 더 보기</button>
<p>본 채용정보는 무단전재, 재배포할 수 없습니다.</p></main>
<script id="__NEXT_DATA__" type="application/json">{json.dumps(NEXT_DATA, ensure_ascii=False)}</script>
</body></html>"""


def test_embedded_posting_data_is_preferred_over_screen_text():
    text, title, _ = html_to_text(PAGE)
    assert title == "평가 연구 엔지니어"
    p = parse_posting(text)
    secs = {s.section for s in p.sentences}
    assert {"intro", "duties", "required", "preferred", "etc"} <= secs  # 접힌 우대 사항·혜택도 들어온다
    blob = " ".join(s.text for s in p.sentences)
    assert "상세 정보 더 보기" not in blob and "무단전재" not in blob


def test_jsonld_jobposting_fallback():
    desc = "<p>주요 업무</p><ul><li>" + "평가 도구를 개발합니다. " * 20 + "</li></ul>"
    page = ('<html><body><p>메뉴</p><script type="application/ld+json">'
            + json.dumps({"@type": "JobPosting", "title": "엔지니어", "description": desc}, ensure_ascii=False)
            + "</script></body></html>")
    text, title, _ = html_to_text(page)
    assert title == "엔지니어" and "평가 도구를 개발합니다" in text and "메뉴" not in text


def test_plain_page_still_works():
    text, _, _ = html_to_text("<html><body><h2>주요 업무</h2><p>배포 자동화</p></body></html>")
    assert "배포 자동화" in text


def test_site_chrome_lines_are_dropped_and_info_labels_go_to_etc():
    raw = "\n".join([
        "자격 요건", "- 파이썬 경험", "상세 정보 더 보기", "기술 스택 • 툴", "태그", "마감일", "상시채용",
        "근무지역", "서울 강남구", "팔로우", "본 채용정보는 회사의 동의없이 무단전재, 재배포할 수 없습니다.",
        "더 많은 포지션을 찾아 볼까요?", "탐색하기",
    ])
    p = parse_posting(raw)
    assert [s.text for s in p.sentences if s.section == "required"] == ["파이썬 경험"]
    assert {s.text for s in p.sentences if s.section == "etc"} == {"상시채용", "서울 강남구"}
    assert is_site_chrome("© 2026 Example Inc. All rights reserved.")
    assert not is_site_chrome("저작권 관련 도구를 개발합니다")  # 일반 업무 문장은 남긴다


def test_research_record_gate_and_or_alternatives():
    p = parse_posting("자격 요건\n- 국제 학회에 논문을 게재한 경험\n- 또는 관련 오픈소스에 기여한 first-author publication\n"
                      "우대 사항\n- 논문 게재 경험")
    gates = find_gates(p)
    g = next(g for g in gates if g.label.startswith("논문·특허 실적"))
    assert g.sent_ids == ["required-1", "required-2"] and "둘 중 하나" in g.label
    assert all(not sid.startswith("preferred") for gt in gates for sid in gt.sent_ids)


def test_company_from_embedded_data_goes_into_title():
    data = json.loads(json.dumps(NEXT_DATA))
    data["props"]["pageProps"]["initialData"]["company"] = {"name": "가상회사", "id": 1}
    page = PAGE.replace(json.dumps(NEXT_DATA, ensure_ascii=False), json.dumps(data, ensure_ascii=False))
    _, title, _ = html_to_text(page)
    assert title == "[가상회사] 평가 연구 엔지니어"
