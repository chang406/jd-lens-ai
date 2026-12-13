"""골든 라벨 평가 하네스 (F12). 구현과 독립: classify_fn만 있으면 채점한다.

골든 데이터는 저장소 밖에 둔다 (--golden-dir / env JDLENS_GOLDEN_DIR / ~/Developer/golden-postings).
채점은 문장 ID가 아니라 정규화한 텍스트 정렬로 한다.
"""
from __future__ import annotations

import json
import os
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

DEV = ("deepfine_366987", "dakicloud_325537")
TEST = ("upstage_329604", "navercloud_286405")
SPLITS = {"dev": DEV, "test": TEST, "all": DEV + TEST}

GOLD_LABELS = ("unique", "common", "skip", "not_unique", "excluded")
PRED_COLS = ("unique", "common", "skip", "unaligned")
SYS_TO_GOLD = {"unique": "unique", "common": "common", "info": "skip"}
FUZZY_THRESHOLD = 0.6
MIN_CONTAIN_LEN = 6  # 이보다 짧은 문장은 포함 관계로 짝짓지 않는다

ClassifyFn = Callable[[str], "list[tuple[str, str]]"]
SignalsFn = Callable[[str], "list[tuple[list[str], str]]"]

_BULLETS = "●•·-*▪○◦■▶◆※"
_LEAD = re.compile(r"^[\s" + re.escape(_BULLETS) + r"]*(?:\d+\s*[.)]\s+)?[\s" + re.escape(_BULLETS) + r"]*")


def default_golden_dir() -> Path:
    return Path(os.environ.get("JDLENS_GOLDEN_DIR") or "~/Developer/golden-postings").expanduser()


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFKC", text)
    t = re.sub(r"\s+", " ", t).strip()
    t = _LEAD.sub("", t)
    return t.lower().strip()


def _grams(s: str) -> set[str]:
    s = s.replace(" ", "")
    return {s[i:i + 3] for i in range(len(s) - 2)} or ({s} if s else set())


def similarity(a: str, b: str) -> float:
    ga, gb = _grams(a), _grams(b)
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / len(ga | gb)


def align(gold_text: str, system_texts: list[str]) -> tuple[list[int], str]:
    """골든 문장 하나를 덮는 시스템 문장 인덱스들과 방법("exact"|"contain"|"fuzzy"|"none")."""
    g = normalize(gold_text)
    sysn = [normalize(t) for t in system_texts]
    exact = [i for i, s in enumerate(sysn) if s == g]
    if exact:
        return exact[:1], "exact"
    if len(g) >= MIN_CONTAIN_LEN:
        outer = [i for i, s in enumerate(sysn) if g in s]  # 시스템 문장이 더 길다
        if outer:
            return outer[:1], "contain"
        inner = [i for i, s in enumerate(sysn) if len(s) >= MIN_CONTAIN_LEN and s in g]
        if inner:
            return inner, "contain"
    best, best_i = 0.0, -1
    for i, s in enumerate(sysn):
        sim = similarity(g, s)
        if sim > best:
            best, best_i = sim, i
    if best >= FUZZY_THRESHOLD:
        return [best_i], "fuzzy"
    return [], "none"


def _merge_class(classes: list[str]) -> str:
    """여러 시스템 문장이 하나의 골든 문장을 덮으면 다수결, 동률이면 unique 우선."""
    mapped = [SYS_TO_GOLD.get(c, "skip") for c in classes]
    cnt = Counter(mapped)
    top = max(cnt.values())
    for c in ("unique", "common", "skip"):
        if cnt.get(c) == top:
            return c
    return "skip"


# ---------------- 로딩 ----------------

def strip_metadata(raw: str) -> str:
    lines = raw.splitlines()
    i = 0
    while i < len(lines) and lines[i].startswith("# "):
        i += 1
    return "\n".join(lines[i:])


def load_golden(golden_dir: Path) -> dict[str, list[dict]]:
    data = json.loads((Path(golden_dir) / "golden_labels.json").read_text(encoding="utf-8"))
    return data["postings"]


def load_raw(golden_dir: Path, key: str) -> str:
    return strip_metadata((Path(golden_dir) / f"{key}.txt").read_text(encoding="utf-8"))


# ---------------- 결과 ----------------

@dataclass
class Miss:
    posting: str
    sent_id: str
    text: str
    gold: str
    pred: str


@dataclass
class PostingResult:
    key: str
    confusion: dict[str, dict[str, int]] = field(default_factory=dict)
    methods: dict[str, int] = field(default_factory=dict)
    errors: list[Miss] = field(default_factory=list)
    n_gold: int = 0
    n_unaligned: int = 0
    c3: dict[str, bool | None] | None = None

    def metrics(self) -> dict[str, float | None]:
        return metrics_from_confusion(self.confusion)


def _empty_conf() -> dict[str, dict[str, int]]:
    return {g: {p: 0 for p in PRED_COLS} for g in GOLD_LABELS}


def _div(a: float, b: float) -> float | None:
    return a / b if b else None


def metrics_from_confusion(conf: dict[str, dict[str, int]]) -> dict[str, float | None]:
    def col(p: str, golds: tuple[str, ...]) -> int:
        return sum(conf[g][p] for g in golds)

    u_total = sum(conf["unique"].values())
    c_total = sum(conf["common"].values())
    u_rec = _div(conf["unique"]["unique"], u_total)
    c_rec = _div(conf["common"]["common"], c_total)
    judged = ("unique", "common", "not_unique")
    u_prec = _div(conf["unique"]["unique"], col("unique", judged))
    c_prec = _div(conf["common"]["common"], col("common", judged))

    def f1(p, r):
        if p is None or r is None:
            return None
        return 0.0 if p + r == 0 else 2 * p * r / (p + r)

    fu, fc = f1(u_prec, u_rec), f1(c_prec, c_rec)
    macro = (fu + fc) / 2 if fu is not None and fc is not None else None
    return {"unique_recall": u_rec, "common_recall": c_rec, "unique_precision": u_prec,
            "common_precision": c_prec, "f1_unique": fu, "f1_common": fc, "macro_f1": macro,
            "n_unique": u_total, "n_common": c_total}


@dataclass
class EvalResult:
    split: str
    postings: dict[str, PostingResult]
    aggregate: dict[str, float | None] = field(default_factory=dict)
    aggregate_confusion: dict[str, dict[str, int]] = field(default_factory=dict)
    n_gold: int = 0
    n_unaligned: int = 0

    def to_dict(self) -> dict:
        return {
            "split": self.split,
            "aggregate": self.aggregate,
            "confusion": self.aggregate_confusion,
            "n_gold": self.n_gold,
            "n_unaligned": self.n_unaligned,
            "postings": {k: {"metrics": p.metrics(), "confusion": p.confusion, "n_gold": p.n_gold,
                             "n_unaligned": p.n_unaligned, "align_methods": p.methods, "c3": p.c3}
                         for k, p in self.postings.items()},
        }


def _c3_check(gold: list[dict], system: list[tuple[str, str]], raw: str,
              signals_fn: SignalsFn | None) -> dict[str, bool | None]:
    """업스테이지 기대값: 자동화 루프 문장 = 강한 신호, Python 필수 문장 = 공통."""
    texts = [t for t, _ in system]
    res: dict[str, bool | None] = {"automation_loop_strong": None, "python_common": None}
    loop = next((s for s in gold if all(k in s["text"] for k in ("문제 해결", "자동화", "표준화"))), None)
    if loop is not None and signals_fn is not None:
        ok = False
        for sig_texts, level in signals_fn(raw):
            if level != "strong":
                continue
            if any(align(loop["text"], [t])[0] for t in sig_texts):
                ok = True
                break
        res["automation_loop_strong"] = ok
    py = next((s for s in gold if s.get("section") == "required" and "python" in s["text"].lower()), None)
    if py is not None:
        idx, _ = align(py["text"], texts)
        res["python_common"] = bool(idx) and _merge_class([system[i][1] for i in idx]) == "common"
    return res


def evaluate_posting(key: str, gold: list[dict], raw: str, classify_fn: ClassifyFn,
                     signals_fn: SignalsFn | None = None) -> PostingResult:
    system = classify_fn(raw)
    texts = [t for t, _ in system]
    pr = PostingResult(key=key, confusion=_empty_conf(), n_gold=len(gold))
    for g in gold:
        label = g["label"]
        if label not in pr.confusion:
            continue
        idx, method = align(g["text"], texts)
        pr.methods[method] = pr.methods.get(method, 0) + 1
        if not idx:
            pred = "unaligned"
            pr.n_unaligned += 1
        else:
            pred = _merge_class([system[i][1] for i in idx])
        pr.confusion[label][pred] += 1
        if label in ("unique", "common") and pred != label:
            pr.errors.append(Miss(key, g.get("sent_id", ""), g["text"], label, pred))
    if key.startswith("upstage"):
        pr.c3 = _c3_check(gold, system, raw, signals_fn)
    return pr


def evaluate(classify_fn: ClassifyFn, golden_dir: Path | str | None = None, split: str = "dev",
             signals_fn: SignalsFn | None = None) -> EvalResult:
    if split not in SPLITS:
        raise ValueError(f"split must be one of {sorted(SPLITS)}")
    gdir = Path(golden_dir) if golden_dir else default_golden_dir()
    labels = load_golden(gdir)
    res = EvalResult(split=split, postings={}, aggregate_confusion=_empty_conf())
    for key in SPLITS[split]:
        if key not in labels:
            continue
        pr = evaluate_posting(key, labels[key], load_raw(gdir, key), classify_fn, signals_fn)
        res.postings[key] = pr
        res.n_gold += pr.n_gold
        res.n_unaligned += pr.n_unaligned
        for g in GOLD_LABELS:
            for p in PRED_COLS:
                res.aggregate_confusion[g][p] += pr.confusion[g][p]
    res.aggregate = metrics_from_confusion(res.aggregate_confusion)
    return res


# ---------------- 우리 구현 ----------------

def ours_fns() -> tuple[ClassifyFn, SignalsFn]:
    """우리 패키지로 (classify_fn, signals_fn)을 만든다 (지연 import)."""
    from jdlens.engine.baseline import load_baseline
    from jdlens.engine.classify import classify
    from jdlens.engine.signals import build_signals
    from jdlens.intake.posting import parse_posting

    baseline = load_baseline()

    def _run(raw: str):
        posting = parse_posting(raw)
        judgements = classify(posting, baseline)
        return posting, judgements

    def classify_fn(raw: str) -> list[tuple[str, str]]:
        posting, judgements = _run(raw)
        cls = {j.sent_id: j.cls for j in judgements}
        return [(s.text, cls.get(s.sent_id, "info")) for s in posting.sentences]

    def signals_fn(raw: str) -> list[tuple[list[str], str]]:
        posting, judgements = _run(raw)
        return [([posting.text_of(i) or "" for i in sig.sent_ids], sig.level)
                for sig in build_signals(posting, judgements, baseline)]

    return classify_fn, signals_fn


def ours_classify_fn() -> ClassifyFn:
    return ours_fns()[0]
