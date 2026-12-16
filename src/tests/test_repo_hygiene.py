"""공개 저장소에 올리면 안 되는 것이 커밋할 파일에 섞였는지 본다 (A52).

파일 종류와 키 모양은 어디서나 검사한다. 실제 공고 문장과 비공개 낱말은 자료 폴더가 있을 때만 대조한다.
걸리면 낱말이나 문장을 출력하지 않고 자료 파일과 줄 번호만 알린다 (공개 CI 기록에 원문이 남지 않게).
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from jdlens.eval.data_dir import REPO_ROOT, data_dir, golden_dir, samples_dir

MIN_LINE_CHARS = 22  # 글자·숫자만 셌을 때. 이보다 짧은 줄은 흔한 요건 표현과 구별되지 않는다
BAD_NAMES = re.compile(r"(^|/)(\.env(\.(?!example$).*)?|local_samples|jd-lens-data)(/|$)|\.(pdf|docx|hwpx?|pem|key)$", re.I)
KEYS = re.compile(r"sk-ant-[\w-]{20,}|gh[pousr]_\w{30,}|github_pat_\w{30,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY")


def committed_files() -> list[str]:
    """추적 중이거나 곧 추가될(무시되지 않은) 파일."""
    try:
        r = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                           cwd=REPO_ROOT, capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git 저장소가 아님")
    return [p for p in r.stdout.decode("utf-8").split("\0") if p and (REPO_ROOT / p).is_file()]


def texts() -> dict[str, str]:
    out = {}
    for p in committed_files():
        raw = (REPO_ROOT / p).read_bytes()
        if b"\0" not in raw[:4096]:
            out[p] = raw.decode("utf-8", "replace")
    return out


def squash(text: str) -> str:
    return re.sub(r"[\W_]+", "", text)


def leaked(files: dict[str, str], sources: list[Path]) -> list[str]:
    hay = {p: squash(t) for p, t in files.items()}
    found = []
    for src in sources:
        for n, line in enumerate(src.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            s = squash(line)
            if len(s) >= MIN_LINE_CHARS and not line.startswith("#"):
                found += [f"{p} ← {src.name}:{n}" for p, t in hay.items() if s in t]
    return found


def test_no_private_file_types():
    assert [p for p in committed_files() if BAD_NAMES.search(p)] == []


def test_no_keys():
    assert [p for p, t in texts().items() if KEYS.search(t)] == []


def test_no_real_posting_lines():
    sources = [*sorted(golden_dir().glob("*.txt")), *sorted(samples_dir().rglob("*.txt"))]
    if not sources:
        pytest.skip("자료 폴더 없음 (저장소 밖)")
    assert leaked(texts(), sources) == []


def test_no_private_terms():
    path = data_dir() / "private_terms.txt"
    if not path.exists():
        pytest.skip("자료 폴더 없음 (저장소 밖)")
    terms = [(n, t.strip()) for n, t in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
             if t.strip() and not t.startswith("#")]
    assert [f"{p} ← private_terms.txt:{n}" for p, t in texts().items() for n, w in terms if w.casefold() in t.casefold()] == []


def test_checks_catch_a_leak(tmp_path):
    src = tmp_path / "posting.txt"
    src.write_text("# 제목\n짧은 줄\n- 지어낸 공고 문장으로 검사가 실제로 걸리는지 확인하는 줄입니다.\n", encoding="utf-8")
    copied = {"a.md": "앞글 지어낸 공고 문장으로, 검사가 실제로 걸리는지 확인하는 줄입니다 뒷글", "b.md": "짧은 줄"}
    assert leaked(copied, [src]) == ["a.md ← posting.txt:3"]
    for bad in (".env", "x/.env.local", "docs/a.PDF", "local_samples/a.txt", "이력서.docx"):
        assert BAD_NAMES.search(bad), bad
    for ok in (".env.example", "docs/DEPLOY.md", "src/jdlens/eval/data_dir.py"):
        assert not BAD_NAMES.search(ok), ok
    assert KEYS.search("sk-ant-" + "a" * 24)
