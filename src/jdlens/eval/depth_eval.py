"""python -m jdlens.eval depth [--split dev|test] : 증거 깊이(F14) 라벨셋 정확도.

라벨셋은 지어낸 예시 줄이다(`src/tests/fixtures/depth_lines.json`). 규칙은 dev만 보고 고치고,
test는 마지막에 한 번 잰다. test의 틀린 줄 목록은 --show-test-errors 없이는 보이지 않는다.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from jdlens.engine.depth import line_depth
from jdlens.engine.framework import load_framework
from jdlens.eval.data_dir import REPO_ROOT

LABELSET = REPO_ROOT / "src" / "tests" / "fixtures" / "depth_lines.json"
EXACT_MIN = 0.80
WITHIN_ONE_MIN = 0.95


def load_lines(split: str, path: Path = LABELSET) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return [ln for ln in data["lines"] if split == "all" or ln["split"] == split]


def score(lines: list[dict]) -> dict:
    """정확히 맞춤, ±1 이내(판정 없음은 같을 때만 맞음), 틀린 줄."""
    fw = load_framework()
    exact = near = 0
    errors = []
    for ln in lines:
        gold, pred = ln["level"], line_depth(ln["id"], ln["text"], fw).level
        if gold == pred:
            exact += 1
            near += 1
        else:
            if gold is not None and pred is not None and abs(gold - pred) <= 1:
                near += 1
            errors.append({"id": ln["id"], "gold": gold, "pred": pred, "text": ln["text"]})
    n = len(lines)
    return {"version": fw.version, "n": n, "exact": exact, "within_one": near,
            "exact_rate": round(exact / n, 3) if n else None,
            "within_one_rate": round(near / n, 3) if n else None, "errors": errors}


def run(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m jdlens.eval depth")
    ap.add_argument("--split", choices=["dev", "test", "all"], default="dev")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--show-test-errors", action="store_true", help="test 셋의 틀린 줄도 출력")
    args = ap.parse_args(argv)
    res = score(load_lines(args.split))
    if args.split != "dev" and not args.show_test_errors:
        res["errors"] = [{"id": e["id"], "gold": e["gold"], "pred": e["pred"]} for e in res["errors"]]
    if args.json:
        print(json.dumps({args.split: res}, ensure_ascii=False, indent=2))
        return 0
    print(f"=== 증거 깊이 / split={args.split} / {res['version']} ({res['n']}줄) ===")
    print(f"정확히 맞춤 {res['exact']}/{res['n']} = {res['exact_rate']}  (목표 ≥ {EXACT_MIN})")
    print(f"±1 이내    {res['within_one']}/{res['n']} = {res['within_one_rate']}  (목표 ≥ {WITHIN_ONE_MIN})")
    for e in res["errors"]:
        print(f"  #{e['id']} 라벨 {e['gold']} → 판정 {e['pred']}" + (f" | {e['text']}" if "text" in e else ""))
    return 0
