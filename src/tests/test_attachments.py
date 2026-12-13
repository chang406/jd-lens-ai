"""내 자료 첨부 (D32). 네트워크 없이 httpx.MockTransport로 GitHub 응답을 흉내 낸다."""
import httpx
import pytest

from jdlens.models import ToolError
from jdlens.tools import attachments as at
from jdlens.tools.materials import load_my_materials


def _minimal_pdf(text: str) -> bytes:
    """글자 한 줄이 든 가장 작은 PDF."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for i, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return out


def test_reads_text_files_in_utf8_and_cp949():
    assert at.read_upload("resume.md", "GPU 서버 운영".encode("utf-8")) == "GPU 서버 운영"
    assert at.read_upload("resume.txt", "배포 스크립트 작성".encode("cp949")) == "배포 스크립트 작성"


def test_reads_pdf_text():
    pytest.importorskip("pypdf")
    assert "Kubernetes operator" in at.read_upload("cv.pdf", _minimal_pdf("Kubernetes operator"))


@pytest.mark.parametrize(("name", "data"), [("photo.png", b"\x89PNG"), ("empty.txt", b"   "), ("broken.pdf", b"nope")])
def test_rejects_unreadable_files(name, data):
    pytest.importorskip("pypdf")
    assert isinstance(at.read_upload(name, data), ToolError)


def test_long_source_is_clipped():
    text = at.read_upload("long.txt", ("가" * (at.MAX_SOURCE_CHARS + 100)).encode())
    assert text.endswith("(이하 생략)") and len(text) < at.MAX_SOURCE_CHARS + 20


def test_parses_github_links():
    repos = at.parse_github_links("https://github.com/me/infra-tool\n\nhttps://github.com/me/bench.git/")
    assert repos == [("me", "infra-tool"), ("me", "bench")]
    assert isinstance(at.parse_github_links("https://gitlab.com/me/x"), ToolError)
    assert isinstance(at.parse_github_links("\n".join(f"https://github.com/me/r{i}" for i in range(6))), ToolError)


def _client(routes: dict[str, httpx.Response]) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(lambda req: routes.get(str(req.url), httpx.Response(404))))


def test_fetches_repo_info_and_readme():
    client = _client({
        "https://api.github.com/repos/me/infra-tool": httpx.Response(
            200, json={"description": "설치 점검 CLI", "language": "Python", "topics": ["mlops"]}),
        "https://api.github.com/repos/me/infra-tool/readme": httpx.Response(200, text="# infra-tool\n폐쇄망 설치 자동화"),
    })
    text = at.fetch_github_repo("me", "infra-tool", client)
    assert "설명: 설치 점검 CLI" in text and "주 언어: Python" in text and "폐쇄망 설치 자동화" in text


def test_private_or_missing_repo_is_error():
    assert isinstance(at.fetch_github_repo("me", "secret", _client({})), ToolError)


def test_combined_sources_are_masked_and_numbered():
    combined = at.combine_materials([("resume.txt", "홍길동 010-1234-5678\nGPU 서버 운영"), ("me/infra-tool", "설치 자동화")])
    lines = load_my_materials(combined)
    assert [line.text for line in lines] == [
        "[자료: resume.txt]", "홍길동 [전화번호 가림]", "GPU 서버 운영", "[자료: me/infra-tool]", "설치 자동화"]
