from pathlib import Path

import pytest

from jdlens.intake.posting import parse_posting

FIX = Path(__file__).parent / "fixtures"


def read(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def by_section(p):
    out: dict[str, list[str]] = {}
    for s in p.sentences:
        out.setdefault(s.section, []).append(s.text)
    return out


def test_synthetic_a():
    p = parse_posting(read("posting_synthetic_a.txt"))
    d = by_section(p)
    assert d["intro"] == ["한빛AI ML 플랫폼팀은 연구자가 모델을 더 빨리 실험하도록 돕는 팀입니다."]
    assert len(d["duties"]) == 2 and len(d["required"]) == 3 and len(d["preferred"]) == 2
    assert d["etc"] == ["서류 전형 > 1차 면접 > 2차 면접"]
    assert p.text_of("duties-1") == "GPU 클러스터 운영과 학습 파이프라인 관리"
    assert p.text_of("required-3") == "Linux 환경에 대한 이해"


def test_synthetic_b_markdown_headings():
    p = parse_posting(read("posting_synthetic_b.txt"))
    d = by_section(p)
    assert d["intro"] == [
        "We run the inference platform for every product team.",
        "We care about cost per request.",
    ]
    assert len(d["duties"]) == 2 and len(d["required"]) == 2
    assert d["preferred"] == ["Experience writing postmortem reports"]
    assert d["etc"] == ["Remote friendly"]
    assert [s.sent_id for s in p.sentences if s.section == "intro"] == ["intro-1", "intro-2"]


def test_synthetic_c_numbered_headings_and_paren_bullets():
    p = parse_posting(read("posting_synthetic_c.txt"))
    d = by_section(p)
    assert d["duties"] == [
        "사내 모델 배포 플랫폼을 운영합니다.",
        "모델 평가 결과를 리포트로 정리해 연구팀에 공유합니다.",
    ]
    assert d["required"] == ["클라우드 환경에서 서비스를 운영해 본 분", "Git 사용에 익숙한 분"]
    assert d["preferred"] == ["사내 교육 자료를 만들어 본 분"]
    assert d["etc"] == ["정규직, 서울 강남구"]
    assert "intro" not in d


def test_wanted_style():
    p = parse_posting(read("posting_wanted_style.txt"), source_url="https://x.invalid/1")
    d = by_section(p)
    assert p.title == "한빛 ML 엔지니어"
    assert p.source_url == "https://x.invalid/1"
    assert all("포지션 상세" not in s.text for s in p.sentences)
    assert all(not s.text.startswith("#") for s in p.sentences)
    assert d["intro"] == [
        "한빛AI는 모델 서빙 플랫폼을 만드는 회사입니다.",
        "우리는 연구자의 시간을 아끼는 일을 합니다.",
    ]
    assert d["duties"][0] == "GPU 클러스터 비용을 추적하는 도구를 개발합니다."
    assert d["duties"][1] == "서빙 지연 3.5초 이상 구간을 분석하고 v2.1.0 배포 절차를 개선합니다."
    assert d["required"] == ["Python 3년 이상", "Kubernetes 운영 경험"]
    assert d["preferred"] == ["장애 회고 문서 작성 경험"]
    assert d["etc"] == ["유연 근무", "도서 구입비 지원"]
    assert not any(s.text.startswith("•") for s in p.sentences)


@pytest.mark.parametrize("heading,section", [
    ("[주요 업무]", "duties"), ("주요업무", "duties"), ("## What you'll do", "duties"),
    ("담당업무", "duties"), ("하는 일", "duties"), ("■ 자격요건", "required"), ("자격 요건", "required"),
    ("필수 요건", "required"), ("지원자격", "required"), ("Requirements", "required"),
    ("우대 사항", "preferred"), ("우대사항", "preferred"), ("이런 분이면 더 좋아요", "preferred"),
    ("Nice to have", "preferred"), ("About the team", "intro"), ("혜택 및 복지", "etc"),
    ("채용 절차", "etc"), ("전형 절차", "etc"), ("근무 조건", "etc"), ("고용조건", "etc"),
    ("【자격요건】", "required"), ("자격요건:", "required"),
])
def test_headings(heading, section):
    p = parse_posting(f"앞부분 소개 문장\n{heading}\n- 항목 하나\n")
    assert [(s.section, s.text) for s in p.sentences] == [("intro", "앞부분 소개 문장"), (section, "항목 하나")]


@pytest.mark.parametrize("marker", ["-", "*", "•", "●", "·", "○", "▪", "1.", "2)"])
def test_bullet_markers_stripped_only(marker):
    p = parse_posting(f"[자격요건]\n{marker} Python  3.11 경험, (필수)\n")
    assert p.sentences[0].text == "Python  3.11 경험, (필수)"


def test_sentence_split_ko_en():
    p = parse_posting("우리는 팀입니다. 함께 일해요! 괜찮나요? We ship fast. Join us.")
    assert [s.text for s in p.sentences] == [
        "우리는 팀입니다.", "함께 일해요!", "괜찮나요?", "We ship fast.", "Join us.",
    ]


def test_no_split_in_numbers_versions_urls():
    p = parse_posting("Python 3.11과 PyTorch 2.1.0을 씁니다. 자세한 내용은 https://example.com/a.b/c 참고. 평점 4.5 점.")
    texts = [s.text for s in p.sentences]
    assert texts[0] == "Python 3.11과 PyTorch 2.1.0을 씁니다."
    assert texts[1] == "자세한 내용은 https://example.com/a.b/c 참고."
    assert texts[2] == "평점 4.5 점."


def test_metadata_ignored_and_title_param_wins():
    t = "# source: http://a\n# fetched_at: 2026\n# title: 메타 제목\n\n본문 문장입니다.\n"
    assert parse_posting(t).title == "메타 제목"
    assert parse_posting(t, title="직접").title == "직접"
    assert [s.text for s in parse_posting(t).sentences] == ["본문 문장입니다."]


def test_empty_and_short_lines_dropped():
    p = parse_posting("\n\n a\n\n[주요업무]\n-\n- x\n- 의미 있는 항목\n")
    assert [s.text for s in p.sentences] == ["의미 있는 항목"]
    assert p.sentences[0].sent_id == "duties-1"


def test_repeated_section_continues_numbering():
    p = parse_posting("[기타]\n- 항목하나\n[주요업무]\n- 항목둘\n[근무조건]\n- 항목셋\n")
    assert [s.sent_id for s in p.sentences] == ["etc-1", "duties-1", "etc-2"]


def test_deterministic_and_text_faithful():
    src = read("posting_wanted_style.txt")
    assert parse_posting(src) == parse_posting(src)
    for s in parse_posting(src).sentences:
        assert s.text in src


def test_empty_input():
    assert parse_posting("").sentences == []
