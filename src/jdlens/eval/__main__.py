"""python -m jdlens.eval [--split dev|test|all] [--system ours|prototype|both] ...

python -m jdlens.eval depth [--split dev|test] : 증거 깊이 라벨셋 (F14)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from jdlens.eval.golden import GOLD_LABELS, PRED_COLS, EvalResult, default_golden_dir, evaluate


def _f(x) -> str:
    return "  n/a" if x is None else f"{x:5.2f}"


def _metric_row(name: str, m: dict) -> str:
    return (f"{name:<22} 고유재현 {_f(m['unique_recall'])}  공통재현 {_f(m['common_recall'])}  "
            f"고유정밀 {_f(m['unique_precision'])}  macroF1 {_f(m['macro_f1'])}  "
            f"(U={m['n_unique']}, C={m['n_common']})")


def _conf_table(conf: dict) -> list[str]:
    lines = ["  golden \\ pred   " + "".join(f"{p:>11}" for p in PRED_COLS)]
    for g in GOLD_LABELS:
        lines.append(f"  {g:<14} " + "".join(f"{conf[g][p]:>11}" for p in PRED_COLS))
    return lines


def render(label: str, res: EvalResult, verbose: bool, show_errors: bool) -> str:
    out = [f"=== {label} / split={res.split} (골든 {res.n_gold}문장, 정렬 실패 {res.n_unaligned}) ==="]
    for key, pr in res.postings.items():
        out.append(_metric_row(key, pr.metrics()))
        if pr.c3 is not None:
            out.append(f"  C3: {pr.c3}")
    out.append(_metric_row(f"[{res.split} 합계]", res.aggregate))
    out += _conf_table(res.aggregate_confusion)
    if verbose and show_errors:
        out.append("-- 오분류 (unique/common) --")
        for pr in res.postings.values():
            for e in pr.errors:
                out.append(f"  [{e.posting}] {e.sent_id} gold={e.gold} pred={e.pred} | {e.text[:90]}")
    elif verbose:
        out.append("-- test 셋 오분류 목록은 봉인됨 (--show-test-errors) --")
    return "\n".join(out)


def run(argv: list[str] | None = None) -> int:
    args_in = sys.argv[1:] if argv is None else argv
    if args_in[:1] == ["depth"]:  # 증거 깊이 라벨셋 (F14)
        from jdlens.eval.depth_eval import run as run_depth
        return run_depth(args_in[1:])
    ap = argparse.ArgumentParser(prog="python -m jdlens.eval")
    ap.add_argument("--split", choices=["dev", "test", "all"], default="dev")
    ap.add_argument("--system", choices=["ours", "prototype", "both"], default="ours")
    ap.add_argument("--golden-dir", default=None)
    ap.add_argument("--prototype-dir", default="../jd-lens-prototype", help="초기 프로토타입 체크아웃 (git worktree add <dir> v1-archive)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--verbose", action="store_true", help="오분류 문장 목록 (dev만)")
    ap.add_argument("--show-test-errors", action="store_true", help="test 셋 오분류 목록도 출력")
    args = ap.parse_args(argv)

    gdir = Path(args.golden_dir) if args.golden_dir else default_golden_dir()
    if not (gdir / "golden_labels.json").exists():
        print(f"골든 폴더를 찾을 수 없음: {gdir}", file=sys.stderr)
        return 2

    runs: list[tuple[str, object, object]] = []
    if args.system in ("ours", "both"):
        from jdlens.eval.golden import ours_fns
        c, s = ours_fns()
        runs.append(("ours", c, s))
    if args.system in ("prototype", "both"):
        from jdlens.eval.prototype_adapter import prototype_classify_fn
        runs.append(("초기 프로토타입(비공통=고유)", prototype_classify_fn(args.prototype_dir, "plain"), None))
        runs.append(("초기 프로토타입(etc=skip)", prototype_classify_fn(args.prototype_dir, "skip_etc"), None))

    splits = ["dev", "test"] if args.split == "all" else [args.split]
    payload, blocks = {}, []
    for label, c, s in runs:
        for sp in splits:
            res = evaluate(c, gdir, sp, signals_fn=s)
            payload.setdefault(label, {})[sp] = res.to_dict()
            show = sp == "dev" or args.show_test_errors
            blocks.append(render(label, res, args.verbose, show))
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print("\n\n".join(blocks))
    return 0


def main() -> None:
    sys.exit(run())


if __name__ == "__main__":
    main()
