"""내 자료 첨부: 파일(txt·md·pdf)과 GitHub 저장소 링크를 텍스트로 모은다 (DECISION D32). LLM을 부르지 않는다.

- 파일은 메모리에서만 읽고 저장하지 않는다 (D15).
- GitHub은 사용자가 준 저장소 링크만, 링크마다 저장소 정보와 README 1건만 가져온다 (CLAUDE.md §6).
- 합친 텍스트는 load_my_materials로 넘겨 연락처를 가리고 줄 번호를 붙인다.
"""
from __future__ import annotations

import io
import re

import httpx

from jdlens.models import ToolError

MAX_SOURCE_CHARS = 8000  # 자료 1건당. 비용과 문맥 크기를 묶는다
MAX_GITHUB_LINKS = 5
TEXT_SUFFIXES = (".txt", ".md", ".markdown")
_GITHUB = re.compile(r"^https?://(?:www\.)?github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?/?(?:[#?].*)?$")


def _clip(text: str) -> str:
    text = text.strip()
    return text if len(text) <= MAX_SOURCE_CHARS else text[:MAX_SOURCE_CHARS] + "\n(이하 생략)"


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp949"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _read_pdf(data: bytes) -> str | ToolError:
    try:
        from pypdf import PdfReader
    except ImportError:
        return ToolError(error="PDF를 읽으려면 pypdf가 필요합니다 (pip install -r requirements.txt)")
    try:
        reader = PdfReader(io.BytesIO(data))
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    except Exception as exc:  # noqa: BLE001 — 깨진 PDF는 사용자에게 사유만 알린다
        return ToolError(error=f"PDF를 읽지 못했습니다: {type(exc).__name__}")


def read_upload(name: str, data: bytes) -> str | ToolError:
    """첨부 파일 1건을 텍스트로 읽는다."""
    lowered = name.lower()
    if lowered.endswith(TEXT_SUFFIXES):
        text = _decode(data)
    elif lowered.endswith(".pdf"):
        text = _read_pdf(data)
        if isinstance(text, ToolError):
            return text
    else:
        return ToolError(error=f"{name}: txt, md, pdf 파일만 읽을 수 있습니다")
    if not text.strip():
        return ToolError(error=f"{name}: 글자를 찾지 못했습니다 (스캔한 PDF는 읽지 못합니다)")
    return _clip(text)


def parse_github_links(text: str) -> list[tuple[str, str]] | ToolError:
    """줄마다 GitHub 저장소 링크 1개. (owner, repo) 목록을 돌려준다."""
    links = [line.strip() for line in text.splitlines() if line.strip()]
    if len(links) > MAX_GITHUB_LINKS:
        return ToolError(error=f"GitHub 링크는 최대 {MAX_GITHUB_LINKS}개까지 넣을 수 있습니다")
    repos = []
    for link in links:
        match = _GITHUB.match(link)
        if not match:
            return ToolError(error=f"GitHub 저장소 주소가 아닙니다: {link}")
        repos.append((match.group(1), match.group(2)))
    return repos


def fetch_github_repo(owner: str, repo: str, client: httpx.Client) -> str | ToolError:
    """공개 저장소의 설명·언어·주제와 README를 가져온다."""
    base = f"https://api.github.com/repos/{owner}/{repo}"
    try:
        info = client.get(base, headers={"Accept": "application/vnd.github+json"})
        if info.status_code != 200:
            return ToolError(error=f"{owner}/{repo}: 저장소를 열지 못했습니다 (HTTP {info.status_code}, 비공개일 수 있습니다)")
        readme = client.get(f"{base}/readme", headers={"Accept": "application/vnd.github.raw"})
    except httpx.HTTPError as exc:
        return ToolError(error=f"{owner}/{repo}: 연결에 실패했습니다 ({type(exc).__name__})")
    meta = info.json()
    lines = [f"저장소: {owner}/{repo}"]
    if meta.get("description"):
        lines.append(f"설명: {meta['description']}")
    if meta.get("language"):
        lines.append(f"주 언어: {meta['language']}")
    if meta.get("topics"):
        lines.append(f"주제: {', '.join(meta['topics'])}")
    lines.append(readme.text if readme.status_code == 200 else "(README 없음)")
    return _clip("\n".join(lines))


def default_github_client() -> httpx.Client:
    return httpx.Client(timeout=10, follow_redirects=True, headers={"User-Agent": "JDLens/0.1"})


def combine_materials(sources: list[tuple[str, str]]) -> str:
    """(이름, 텍스트) 목록을 하나의 자료로 합친다. 자료마다 머리줄을 단다."""
    return "\n".join(f"[자료: {label}]\n{text.strip()}" for label, text in sources if text.strip())
