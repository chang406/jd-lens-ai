"""평가 성적표 (A32): README 맨 위 표의 숫자를 다시 만드는 스크립트.

    PYTHONPATH=src python -m jdlens.eval.scorecard                 # 기본 모드만 (무료, 키 불필요)
    PYTHONPATH=src python -m jdlens.eval.scorecard --ai --ai-runs 2 # AI 모드도 (실제 API, 비용 발생)

재는 것
1. 라벨러 일치도: labels_A 대 labels_B, Cohen's kappa (3분류 / 고유 대 나머지)
2. 문장 분류 정확도: 골든 대비 macro F1·고유/공통 재현·정밀, 3분류 정확도 (dev·test·전체)
3. 신호 품질: 골든 고유 문장 중 신호에 들어간 비율, 신호 문장 중 골든 고유 비율
4. 인용 무결성: 리포트의 모든 문장 ID가 공고에 있는가, 따옴표 인용이 공고 원문에 있는가
   (AI 모드는 LLM이 만든 원문에 없는 인용·없는 ID를 검증이 몇 건 걸렀는지도 센다)
5. 비용·속도: 공고 1건당 USD(앱의 가격표로 환산), 걸린 시간
6. 반복 안정성: 같은 입력을 여러 번 돌려 결과가 같은가

출력은 숫자만 담는다. 골든 문장 원문은 리포트에 쓰지 않는다 (CLAUDE.md §5).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import statistics
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

from jdlens.eval.data_dir import measurements_dir
from jdlens.eval.golden import (
    DEV,
    SPLITS,
    TEST,
    align,
    default_golden_dir,
    evaluate,
    load_golden,
    load_raw,
    metrics_from_confusion,
    ours_fns,
)

FIXED_TODAY = date(2026, 12, 14)  # 실행 날짜에 결과가 기대지 않게 고정
KAPPA_LABELS = ("unique", "common", "skip")
MIN_QUOTE = 8
_QUOTE_RE = re.compile(
    r"“([^”\n]{1,400})”|\"([^\"\n]{1,400})\"|‘([^’\n]{1,400})’|'([^'\n]{1,400})'"
    r"|«([^»\n]{1,400})»|「([^」\n]{1,400})」|『([^』\n]{1,400})』"
)


# ---------------------------------------------------------------- 1. 라벨러 일치도


def cohen_kappa(a: list[str], b: list[str]) -> float | None:
    """두 평가자의 같은 길이 라벨 목록 → Cohen's kappa. 기대 일치가 1이면 None."""
    if len(a) != len(b) or not a:
        raise ValueError("같은 길이의 비어 있지 않은 목록이어야 함")
    n = len(a)
    po = sum(x == y for x, y in zip(a, b)) / n
    ca, cb = Counter(a), Counter(b)
    pe = sum(ca[k] * cb[k] for k in set(ca) | set(cb)) / (n * n)
    if pe >= 1:
        return None
    return (po - pe) / (1 - pe)


def annotator_agreement(golden_dir: Path) -> dict[str, Any]:
    la = json.loads((golden_dir / "labels_A.json").read_text(encoding="utf-8"))
    lb = json.loads((golden_dir / "labels_B.json").read_text(encoding="utf-8"))
    all_a: list[str] = []
    all_b: list[str] = []
    per: dict[str, Any] = {}
    for key in sorted(set(la) & set(lb)):
        ma = {x["sent_id"]: x["label"] for x in la[key]}
        mb = {x["sent_id"]: x["label"] for x in lb[key]}
        ids = [i for i in ma if i in mb]
        a = [ma[i] for i in ids]
        b = [mb[i] for i in ids]
        all_a += a
        all_b += b
        per[key] = {"n": len(ids), "agree": sum(x == y for x, y in zip(a, b)), "kappa": cohen_kappa(a, b)}

    def binary(xs: list[str]) -> list[str]:
        return ["unique" if x == "unique" else "other" for x in xs]

    return {
        "n": len(all_a),
        "agree": sum(x == y for x, y in zip(all_a, all_b)),
        "percent_agreement": sum(x == y for x, y in zip(all_a, all_b)) / len(all_a),
        "kappa_3class": cohen_kappa(all_a, all_b),
        "kappa_unique_vs_rest": cohen_kappa(binary(all_a), binary(all_b)),
        "postings": per,
    }


# ---------------------------------------------------------------- 2. 문장 분류


def classification(golden_dir: Path) -> dict[str, Any]:
    classify_fn, signals_fn = ours_fns()
    out: dict[str, Any] = {}
    for split in ("dev", "test", "all"):
        res = evaluate(classify_fn, golden_dir, split, signals_fn=signals_fn)
        conf = res.aggregate_confusion
        judged = sum(conf[g][p] for g in ("unique", "common", "skip") for p in ("unique", "common", "skip", "unaligned"))
        correct = sum(conf[g][g] for g in ("unique", "common", "skip"))
        out[split] = {
            **res.aggregate,
            "accuracy_3class": correct / judged if judged else None,
            "n_judged": judged,
            "n_unaligned": res.n_unaligned,
            "c3": {k: p.c3 for k, p in res.postings.items() if p.c3 is not None},
        }
    return out


# ---------------------------------------------------------------- 3·4. 리포트 단위 검사


def _walk(node: Any, path: str = ""):
    if isinstance(node, dict):
        for k, v in node.items():
            yield from _walk(v, f"{path}.{k}" if path else k)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v, path)
    else:
        yield path, node


def _norm_ws(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


_APP_SOURCE: str | None = None


def _app_source() -> str:
    """앱 코드의 고정 문구 (안내 템플릿 속 따옴표는 공고 인용이 아니다)."""
    global _APP_SOURCE
    if _APP_SOURCE is None:
        root = Path(__file__).resolve().parents[1]
        _APP_SOURCE = _norm_ws(" ".join(p.read_text(encoding="utf-8") for p in sorted(root.rglob("*.py"))
                                        if "eval" not in p.parts))
    return _APP_SOURCE


def quote_audit(report_dict: dict, posting_text: str, known_ids: set[str]) -> dict[str, int]:
    """리포트(공고 본문 자체는 빼고)의 모든 문장 ID·따옴표 인용을 센다. 검증 코드(verify·enrich)와 독립 구현.

    따옴표 안 글(8자 이상)이 공고 원문에도, 이 리포트가 붙인 이름(신호 이름·제안 제목·걸림 조건 요약)에도,
    앱 코드의 고정 문구에도 없으면 '지어낸 인용'으로 센다.
    """
    names = [s.get("name", "") for s in report_dict.get("signals", [])]
    names += [p.get("title", "") for p in report_dict.get("proposals", [])]
    names += [g.get("label", "") for g in report_dict.get("gates", [])]
    hay = _norm_ws(posting_text) + " \n " + " \n ".join(_norm_ws(n) for n in names if n)
    app = _app_source()
    body = {k: v for k, v in report_dict.items() if k not in ("posting", "judgements", "excluded")}
    ids = bad_ids = quotes = bad_quotes = 0
    where: list[str] = []
    for path, value in _walk(body):
        leaf = path.rsplit(".", 1)[-1]
        if leaf in ("sent_id", "sent_ids") and isinstance(value, str):
            ids += 1
            bad_ids += value not in known_ids
        elif isinstance(value, str):
            for m in _QUOTE_RE.finditer(value):
                inner = _norm_ws(next(g for g in m.groups() if g is not None))
                if len(inner) < MIN_QUOTE:
                    continue
                quotes += 1
                if inner not in hay and inner not in app:
                    bad_quotes += 1
                    where.append(f"{path}: {inner[:80]}")  # LLM·앱이 쓴 글 (원문에 없으므로 골든 문장이 아니다)
    return {"pointers": ids, "dangling_pointers": bad_ids, "quotes": quotes, "fabricated_quotes": bad_quotes,
            "fabricated_at": where}


def signal_quality(report, gold: list[dict]) -> dict[str, int]:
    """골든 고유 문장이 신호에 들어갔나 (재현), 신호 문장이 골든 고유인가 (정밀)."""
    sents = report.posting.sentences
    texts = [s.text for s in sents]
    in_signal = {i for sig in report.signals for i in sig.sent_ids}
    sys_gold: dict[str, str] = {}
    gold_unique = gold_unique_hit = 0
    for g in gold:
        idx, _ = align(g["text"], texts)
        for i in idx:
            sys_gold.setdefault(sents[i].sent_id, g["label"])
        if g["label"] == "unique":
            gold_unique += 1
            gold_unique_hit += any(sents[i].sent_id in in_signal for i in idx)
    sig_sents = len(in_signal)
    judged = [sys_gold.get(i) for i in in_signal if sys_gold.get(i) not in (None, "excluded")]
    return {
        "signals": len(report.signals),
        "strong": sum(s.level == "strong" for s in report.signals),
        "gold_unique": gold_unique,
        "gold_unique_in_signal": gold_unique_hit,
        "signal_sentences": sig_sents,
        "signal_sentences_judged": len(judged),
        "signal_sentences_gold_unique": sum(x == "unique" for x in judged),
    }


def _fingerprint(report) -> str:
    d = report.model_dump(mode="json", exclude={"generated_at", "usage"})
    return hashlib.sha256(json.dumps(d, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


def _signal_sets(report) -> set[frozenset[str]]:
    return {frozenset(s.sent_ids) for s in report.signals}


def _jaccard(a: set, b: set) -> float:
    return 1.0 if not a and not b else len(a & b) / len(a | b)


def run_mode(golden_dir: Path, mode: str, runs: int, model: str | None = None) -> dict[str, Any]:
    from jdlens.intake.posting import parse_posting
    from jdlens.models import AnalyzeOptions
    from jdlens.pipeline import analyze

    labels = load_golden(golden_dir)
    opts = AnalyzeOptions(want_proposals=True, want_trends=False)
    per: dict[str, Any] = {}
    for key in DEV + TEST:
        raw = load_raw(golden_dir, key)
        reports, secs = [], []
        for _ in range(runs):
            provider = None
            if mode == "ai":
                from jdlens.ai.provider import AnthropicProvider
                from jdlens.config import Settings

                settings = Settings.from_env()
                if not settings.ai_enabled:
                    settings = settings.model_copy(update={"use_cli_profile": True})
                if model:
                    settings = settings.model_copy(update={"model": model})
                provider = AnthropicProvider(settings)
            posting = parse_posting(raw)
            t0 = time.perf_counter()
            rep = analyze(posting, None, opts, provider, None, FIXED_TODAY)
            secs.append(time.perf_counter() - t0)
            reports.append(rep)
        first = reports[0]
        known = first.posting.ids() if hasattr(first.posting, "ids") else {s.sent_id for s in first.posting.sentences}
        audits = [quote_audit(r.model_dump(mode="json"), raw, set(known)) for r in reports]
        caught = [Counter(v.rule for v in r.excluded) for r in reports]
        fps = [_fingerprint(r) for r in reports]
        sets = [_signal_sets(r) for r in reports]
        pair_j = [_jaccard(sets[i], sets[j]) for i in range(len(sets)) for j in range(i + 1, len(sets))]
        cls_same = len({tuple((j.sent_id, j.cls) for j in r.judgements) for r in reports}) == 1
        per[key] = {
            "split": "dev" if key in DEV else "test",
            "sentences": len(first.posting.sentences),
            "signal_quality": [signal_quality(r, labels[key]) for r in reports],
            "audit": audits,
            "caught_by_verify": [dict(c) for c in caught],
            "ai_fallback_notices": [sum("기본 결과" in n for n in r.notices) for r in reports],
            "named_by_ai": [sum(s.named_by == "ai" for s in r.signals) for r in reports],
            "seconds": secs,
            "cost_usd": [r.usage.cost_usd for r in reports],
            "llm_calls": [r.usage.llm_calls for r in reports],
            "input_tokens": [r.usage.input_tokens + r.usage.cache_read_tokens + r.usage.cache_write_tokens for r in reports],
            "output_tokens": [r.usage.output_tokens for r in reports],
            "identical_runs": len(set(fps)) == 1,
            "classification_identical": cls_same,
            "signal_set_jaccard": pair_j,
        }
    if mode == "ai" and not model:
        from jdlens.config import Settings

        model = Settings.from_env().model
    return {"mode": mode, "runs": runs, "model": model, "postings": per, "summary": summarize(per)}


def summarize(per: dict[str, Any]) -> dict[str, Any]:
    def tot(field: str, sub: str) -> int:
        return sum(x[sub] for p in per.values() for x in p[field])

    runs = sum(len(p["seconds"]) for p in per.values())
    secs = [s for p in per.values() for s in p["seconds"]]
    costs = [c for p in per.values() for c in p["cost_usd"]]
    caught = Counter()
    for p in per.values():
        for c in p["caught_by_verify"]:
            caught.update(c)
    jac = [j for p in per.values() for j in p["signal_set_jaccard"]]
    return {
        "analyses": runs,
        "signal_recall": tot("signal_quality", "gold_unique_in_signal") / max(1, tot("signal_quality", "gold_unique")),
        "signal_precision": tot("signal_quality", "signal_sentences_gold_unique") / max(1, tot("signal_quality", "signal_sentences_judged")),
        "signals_per_posting": tot("signal_quality", "signals") / max(1, runs),
        "pointers": tot("audit", "pointers"),
        "dangling_pointers": tot("audit", "dangling_pointers"),
        "quotes": tot("audit", "quotes"),
        "fabricated_quotes_shown": tot("audit", "fabricated_quotes"),
        "caught_by_verify": dict(caught),
        "ai_fallbacks": sum(sum(p["ai_fallback_notices"]) for p in per.values()),
        "signals_named_by_ai": sum(sum(p["named_by_ai"]) for p in per.values()),
        "seconds_median": statistics.median(secs),
        "seconds_max": max(secs),
        "cost_usd_mean": statistics.mean(costs),
        "cost_usd_max": max(costs),
        "cost_usd_total": sum(costs),
        "llm_calls_mean": statistics.mean(c for p in per.values() for c in p["llm_calls"]),
        "identical_runs_postings": sum(p["identical_runs"] for p in per.values()),
        "classification_identical_postings": sum(p["classification_identical"] for p in per.values()),
        "signal_set_jaccard_mean": statistics.mean(jac) if jac else None,
        "postings": len(per),
    }


# ---------------------------------------------------------------- 출력


def _p(x: float | None, digits: int = 3) -> str:
    return "n/a" if x is None else f"{x:.{digits}f}"


def render_md(card: dict[str, Any]) -> str:
    ag, cl = card["agreement"], card["classification"]
    b = card["basic"]["summary"]
    ai = card.get("ai", {}).get("summary") if card.get("ai") else None
    L = [f"# JD-Lens 평가 성적표 ({card['date']})", "",
         f"골든 공고 {len(SPLITS['all'])}건 (dev {len(DEV)} · test {len(TEST)}), 라벨러 2명. "
         "다시 만들기: `PYTHONPATH=src python -m jdlens.eval.scorecard [--ai]`", "",
         "## 1. 라벨러 일치도 (labels_A 대 labels_B)", "",
         f"- 문장 {ag['n']}개 중 {ag['agree']}개 일치 ({ag['percent_agreement']:.1%})",
         f"- Cohen's kappa 3분류(고유/공통/정보) **{_p(ag['kappa_3class'])}**, 고유 대 나머지 **{_p(ag['kappa_unique_vs_rest'])}**", "",
         "| 공고 | 문장 | 일치 | kappa |", "|---|---|---|---|"]
    for k, v in ag["postings"].items():
        L.append(f"| {k} | {v['n']} | {v['agree']} | {_p(v['kappa'])} |")
    L += ["", "## 2. 문장 분류 (골든 대비, 두 모드 공통)", "",
          "분류(고유/공통/정보)는 두 모드 모두 같은 결정적 코드가 한다. AI는 분류를 바꾸지 않는다.", "",
          "| 분할 | macro F1 | 고유 F1 | 공통 F1 | 고유 재현 | 고유 정밀 | 3분류 정확도 | 고유/공통 문장 |",
          "|---|---|---|---|---|---|---|---|"]
    for sp in ("dev", "test", "all"):
        m = cl[sp]
        L.append(f"| {sp} | {_p(m['macro_f1'])} | {_p(m['f1_unique'])} | {_p(m['f1_common'])} | {_p(m['unique_recall'])} | "
                 f"{_p(m['unique_precision'])} | {_p(m['accuracy_3class'])} | {m['n_unique']}/{m['n_common']} |")
    L += ["", "## 3. 분석 결과 (공고 1건 단위)", "",
          "| 지표 | 기본 모드 | AI 모드 |", "|---|---|---|"]

    def row(name: str, fb: str, fa: str | None) -> None:
        L.append(f"| {name} | {fb} | {fa if fa is not None else '—'} |")

    def g(s, f):
        return None if s is None else f(s)

    row("분석 횟수", str(b["analyses"]), g(ai, lambda s: str(s["analyses"])))
    row("골든 고유 문장이 신호에 들어간 비율", _p(b["signal_recall"]), g(ai, lambda s: _p(s["signal_recall"])))
    row("신호 문장 중 골든 고유 비율", _p(b["signal_precision"]), g(ai, lambda s: _p(s["signal_precision"])))
    row("공고당 신호 수", f"{b['signals_per_posting']:.1f}", g(ai, lambda s: f"{s['signals_per_posting']:.1f}"))
    row("가리킨 문장 ID 중 공고에 없는 것", f"{b['dangling_pointers']} / {b['pointers']}", g(ai, lambda s: f"{s['dangling_pointers']} / {s['pointers']}"))
    row("화면에 나간 인용 중 원문에 없는 것", f"{b['fabricated_quotes_shown']} / {b['quotes']}", g(ai, lambda s: f"{s['fabricated_quotes_shown']} / {s['quotes']}"))
    row("검증이 걸러 낸 AI 출력 (규칙별)", "—", g(ai, lambda s: ", ".join(f"{k} {v}" for k, v in sorted(s["caught_by_verify"].items())) or "0"))
    row("AI 단계 실패로 기본 결과로 돌아간 횟수", "—", g(ai, lambda s: str(s["ai_fallbacks"])))
    row("공고 1건 비용 (평균 / 최대)", "$0", g(ai, lambda s: f"${s['cost_usd_mean']:.3f} / ${s['cost_usd_max']:.3f}"))
    row("공고 1건 시간 (중앙값 / 최대)", f"{b['seconds_median']*1000:.0f}ms / {b['seconds_max']*1000:.0f}ms",
        g(ai, lambda s: f"{s['seconds_median']:.1f}s / {s['seconds_max']:.1f}s"))
    row("LLM 호출 (공고당 평균)", "0", g(ai, lambda s: f"{s['llm_calls_mean']:.1f}"))
    row("반복 실행 시 결과 완전 동일 (공고 수)", f"{b['identical_runs_postings']}/{b['postings']}",
        g(ai, lambda s: f"{s['identical_runs_postings']}/{s['postings']}"))
    row("반복 실행 시 분류 동일 (공고 수)", f"{b['classification_identical_postings']}/{b['postings']}",
        g(ai, lambda s: f"{s['classification_identical_postings']}/{s['postings']}"))
    row("반복 실행 간 신호 묶음 일치 (Jaccard 평균)", _p(b["signal_set_jaccard_mean"]), g(ai, lambda s: _p(s["signal_set_jaccard_mean"])))
    if card.get("ai"):
        L += ["", f"AI 모드: 모델 `{card['ai'].get('model') or '기본값'}`, 공고마다 {card['ai']['runs']}회, 내 자료 없이 제안 켬·동향 끔. "
              f"비용은 앱의 가격표(`ai/provider.py` PRICES)로 환산한 값이다. 총 ${card['ai']['summary']['cost_usd_total']:.3f}."]
    else:
        L += ["", "AI 모드는 이번 실행에서 돌리지 않았다 (`--ai`)."]
    return "\n".join(L) + "\n"


def run(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m jdlens.eval.scorecard")
    ap.add_argument("--golden-dir", default=None)
    ap.add_argument("--basic-runs", type=int, default=3)
    ap.add_argument("--ai", action="store_true", help="AI 모드도 돌린다 (실제 API, 비용 발생)")
    ap.add_argument("--ai-runs", type=int, default=2)
    ap.add_argument("--model", default=None)
    ap.add_argument("--out", default="reports", help="요약 표(scorecard.md)를 둘 곳")
    ap.add_argument("--raw-out", default=None, help="건별 원자료(scorecard.json)를 둘 곳. 기본은 자료 폴더의 measurements/")
    ap.add_argument("--reuse-ai", default=None, help="이전 scorecard.json의 AI 결과를 다시 쓴다 (API 호출 없이 표만 갱신)")
    args = ap.parse_args(argv)

    gdir = Path(args.golden_dir) if args.golden_dir else default_golden_dir()
    if not (gdir / "golden_labels.json").exists():
        print(f"골든 폴더를 찾을 수 없음: {gdir}", file=sys.stderr)
        return 2
    card: dict[str, Any] = {
        "date": date.today().isoformat(),
        "agreement": annotator_agreement(gdir),
        "classification": classification(gdir),
        "basic": run_mode(gdir, "basic", args.basic_runs),
    }
    if args.ai:
        card["ai"] = run_mode(gdir, "ai", args.ai_runs, args.model)
    elif args.reuse_ai:
        card["ai"] = json.loads(Path(args.reuse_ai).read_text(encoding="utf-8")).get("ai")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    raw_out = Path(args.raw_out) if args.raw_out else measurements_dir()
    raw_out.mkdir(parents=True, exist_ok=True)
    (raw_out / "scorecard.json").write_text(json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "scorecard.md").write_text(render_md(card), encoding="utf-8")
    print(render_md(card))
    return 0


if __name__ == "__main__":
    sys.exit(run())
