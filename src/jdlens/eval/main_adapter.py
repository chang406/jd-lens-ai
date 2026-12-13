"""v1(main) 구현용 classify_fn. 두 패키지 모두 이름이 jdlens라서 서브프로세스로 돌린다.

v1에는 'info' 클래스가 없다: 공통(common)이 아니면 전부 unique로 본다.
variant="skip_etc": v1이 etc 섹션(근무조건·혜택 등)으로 나눈 문장은 skip으로 본다.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from jdlens.eval.golden import ClassifyFn

DEFAULT_MAIN_DIR = Path("/work/main")

_SCRIPT = r"""
import sys, json
from datetime import datetime, timezone
from jdlens.tools.posting import build_posting
from jdlens.tools.baseline import compare_with_baseline, load_baseline
raw = sys.stdin.read()
posting = build_posting(raw, None, datetime.now(timezone.utc))
sents = posting.sentences
matches = {m.sent_id: m.common for m in compare_with_baseline(sents, load_baseline())}
print(json.dumps([[s.text, s.section, bool(matches.get(s.sent_id))] for s in sents], ensure_ascii=False))
"""


def main_classify_fn(main_dir: Path | str = DEFAULT_MAIN_DIR, variant: str = "plain") -> ClassifyFn:
    src = Path(main_dir) / "src"
    if not src.is_dir():
        raise FileNotFoundError(f"v1 src not found: {src}")
    if variant not in ("plain", "skip_etc"):
        raise ValueError("variant must be 'plain' or 'skip_etc'")

    def classify_fn(raw: str) -> list[tuple[str, str]]:
        proc = subprocess.run(
            [sys.executable, "-I", "-c", "import sys; sys.path.insert(0, sys.argv[1]); exec(sys.argv[2])",
             str(src), _SCRIPT],
            input=raw, capture_output=True, text=True, encoding="utf-8", timeout=120,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"v1 subprocess failed: {proc.stderr[-500:]}")
        out = []
        for text, section, common in json.loads(proc.stdout):
            if variant == "skip_etc" and section == "etc":
                cls = "info"
            else:
                cls = "common" if common else "unique"
            out.append((text, cls))
        return out

    return classify_fn
