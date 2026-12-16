from jdlens.engine.materials import MAX_CHARS, join_materials, load_materials


def test_masks_emails_and_phones():
    m = load_materials(
        "문의: kim.dev+x@example.co.kr\n"
        "휴대폰 010-1234-5678 / 01012345678 / +82 10 1234 5678 / +82-10-1234-5678\n"
        "사무실 02-123-4567, 031-123-4567\n"
    )
    joined = "\n".join(l.text for l in m.lines)
    assert "@" not in joined
    for frag in ("010-1234", "01012345678", "1234 5678", "02-123", "031-123"):
        assert frag not in joined
    assert m.masked_count == 7
    assert m.lines[0].text == "문의: [이메일]"
    assert m.lines[2].text == "사무실 [전화번호], [전화번호]"


def test_does_not_mask_normal_numbers():
    src = "2023-01-15 ~ 2024-02-20 진행\n처리량 1200000건, 정확도 95.5%\nPython 3.11, 버전 2.1.0"
    m = load_materials(src)
    assert m.masked_count == 0
    assert "\n".join(l.text for l in m.lines) == src


def test_line_ids_skip_empty_lines():
    m = load_materials("첫 줄\n\n   \n둘째 줄\r\n셋째 줄\n")
    assert [(l.line_id, l.text) for l in m.lines] == [(1, "첫 줄"), (2, "둘째 줄"), (3, "셋째 줄")]
    assert m.text_of(2) == "둘째 줄"
    assert m.text_of(9) is None


def test_cap_50000():
    m = load_materials(("가" * 99 + "\n") * 1000)
    assert sum(len(l.text) for l in m.lines) + len(m.lines) - 1 <= MAX_CHARS
    assert MAX_CHARS == 50_000


def test_empty():
    m = load_materials("")
    assert m.lines == [] and m.masked_count == 0


def test_join_materials():
    out = join_materials([("이력서", "줄1\n줄2"), ("깃허브", "README 정리")])
    assert out == "[자료: 이력서]\n줄1\n줄2\n\n[자료: 깃허브]\nREADME 정리"
    assert join_materials([]) == ""
    m = load_materials(out)
    assert m.lines[0].text == "[자료: 이력서]"


def test_is_label_line():
    from jdlens.engine.materials import is_label_line

    for t in ("해결 과정", "[기술 스택]", "GITHUB", "github.com/someone", "GitHub: https://github.com/a/b",
              "Email [이메일]", "01. 프로젝트 개요", "---"):
        assert is_label_line(t), t
    for t in ("Python", "Git, GitHub", "Docker로 배포했습니다", "해결 과정을 문서로 정리", "Claude Haiku 4.5",
              "Node.js", "블로그 서비스 개발"):
        assert not is_label_line(t), t
