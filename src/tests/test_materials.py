import pytest

from jdlens.models import ToolError
from jdlens.tools.materials import EMAIL_MASK, PHONE_MASK, load_my_materials, mask_contacts


@pytest.mark.parametrize("phone", ["010-1234-5678", "01012345678", "+82 10-1234-5678", "02-123-4567"])
def test_phone_is_masked(phone):
    assert mask_contacts(f"연락처 {phone} 입니다") == f"연락처 {PHONE_MASK} 입니다"


def test_email_is_masked():
    assert mask_contacts("메일: hong.gildong+job@example.co.kr") == f"메일: {EMAIL_MASK}"


def test_years_and_metrics_are_not_masked():
    text = "2023-2025 근무, 응답 시간 1200ms에서 300ms로 단축"
    assert mask_contacts(text) == text


def test_lines_are_numbered_without_blank_lines():
    lines = load_my_materials("홍길동 010-1234-5678\n\n  GPU 서버 운영  \n")
    assert [(l.line_id, l.text) for l in lines] == [(1, f"홍길동 {PHONE_MASK}"), (2, "GPU 서버 운영")]


def test_empty_materials_return_error():
    assert isinstance(load_my_materials(" \n\n"), ToolError)
