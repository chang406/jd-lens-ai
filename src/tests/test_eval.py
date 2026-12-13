from pathlib import Path

from jdlens.eval import golden as G
from jdlens.eval.__main__ import run

FIX = Path(__file__).parent / "fixtures" / "golden_mini"


def test_normalize():
    assert G.normalize("  ● 1. Python  등 ") == "python 등"
    assert G.normalize("－ Ａ　Ｂ") == "a b"
    assert G.normalize("• 가나다") == "가나다"


def test_align_exact_contain_fuzzy_none():
    sys_t = ["- 폐쇄망 환경에서 GPU 클러스터를 직접 구축한다", "다른 문장 입니다 전혀"]
    assert G.align("폐쇄망 환경에서 GPU 클러스터를 직접 구축한다", sys_t) == ([0], "exact")
    # 골든이 시스템 문장 안에 포함
    assert G.align("GPU 클러스터를 직접 구축", sys_t) == ([0], "contain")
    # 시스템이 골든보다 짧게 쪼개진 경우: 둘 다 덮음
    split = ["파이썬 경험이 있으신 분", "그리고 쿠버네티스 경험"]
    idx, m = G.align("파이썬 경험이 있으신 분 그리고 쿠버네티스 경험", split)
    assert idx == [0, 1] and m == "contain"
    # 퍼지
    idx, m = G.align("폐쇄망 환경에서 GPU 클러스터를 직접 구축하고 운영한다", ["폐쇄망 환경에서 GPU 클러스터를 직접 구축한다"])
    assert m == "fuzzy" and idx == [0]
    assert G.align("전혀 무관한 영문 text", sys_t)[1] == "none"


def perfect_fn(raw):
    return [("회사 소개 문장입니다 가짜", "info"),
            ("폐쇄망 환경에서 GPU 클러스터를 직접 구축한다", "unique"),
            ("Python 개발 경험", "common"),
            ("Kubernetes 운영 경험 및 모니터링 경험이 있으신 분", "common"),
            ("자동화 및 표준화를 가장 중요하게 생각하는 분", "unique"),
            ("애매한 우대 문장입니다 정말로", "common"),
            ("라벨러가 엇갈린 문장입니다 가짜", "info"),
            ("완전히 다른 가짜 문장 하나", "unique"),
            ("SQL 활용 경험", "common")]


def all_unique_fn(raw):
    return [(t, "unique") for t, _ in perfect_fn(raw)]


def test_split_handling():
    assert G.evaluate(perfect_fn, FIX, "dev").postings == {}  # 미니 픽스처는 dev/test 키가 아님
    assert G.SPLITS["dev"] == ("deepfine_366987", "dakicloud_325537")
    assert G.SPLITS["test"] == ("upstage_329604", "navercloud_286405")
    assert set(G.SPLITS["all"]) == set(G.SPLITS["dev"]) | set(G.SPLITS["test"])


def _mini(fn, signals=None):
    labels = G.load_golden(FIX)
    return {k: G.evaluate_posting(k, labels[k], G.load_raw(FIX, k), fn, signals) for k in labels}


def test_metrics_perfect_and_unaligned_none():
    r = _mini(perfect_fn)["upstage_mini"]
    m = r.metrics()
    assert r.n_unaligned == 0
    assert m["unique_recall"] == 1.0 and m["common_recall"] == 1.0
    # not_unique를 common으로 예측했으므로 unique 정밀도 영향 없음
    assert m["unique_precision"] == 1.0
    # common 정밀도 2/3 (not_unique를 common이라 함) -> F1_c=0.8, F1_u=1.0
    assert abs(m["macro_f1"] - 0.9) < 1e-9
    assert r.confusion["skip"]["skip"] == 1 and r.confusion["excluded"]["skip"] == 1


def test_metrics_all_unique():
    r = _mini(all_unique_fn)["upstage_mini"]
    m = r.metrics()
    assert m["unique_recall"] == 1.0 and m["common_recall"] == 0.0
    # unique/common/not_unique 골든 6개 중 unique 2개 -> 정밀도 2/5 (골든 judged: 2 unique+2 common+1 not_unique=5)
    assert abs(m["unique_precision"] - 2 / 5) < 1e-9
    assert len(r.errors) == 2 and all(e.gold == "common" for e in r.errors)


def test_unaligned_counts_as_miss():
    r = _mini(lambda raw: [("전혀 관련 없는", "unique")])["navercloud_mini"]
    assert r.n_unaligned == 2
    assert r.metrics()["unique_recall"] == 0.0
    assert r.confusion["unique"]["unaligned"] == 1


def test_c3():
    sig = lambda raw: [(["자동화 및 표준화를 가장 중요하게 생각하는 분"], "strong")]
    r = _mini(perfect_fn, sig)["upstage_mini"]
    assert r.c3 == {"automation_loop_strong": None, "python_common": True}  # 픽스처엔 '문제 해결' 문장이 없음


def _make_test_golden(tmp_path):
    import json, shutil
    labels = G.load_golden(FIX)
    # 미니 공고를 test 키로 복제
    out = {"postings": {"upstage_329604": labels["upstage_mini"], "navercloud_286405": labels["navercloud_mini"]}}
    (tmp_path / "golden_labels.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    shutil.copy(FIX / "upstage_mini.txt", tmp_path / "upstage_329604.txt")
    shutil.copy(FIX / "navercloud_mini.txt", tmp_path / "navercloud_286405.txt")
    return tmp_path


def test_aggregate_with_tmp_golden(tmp_path):
    _make_test_golden(tmp_path)
    res = G.evaluate(perfect_fn, tmp_path, "test")
    assert set(res.postings) == {"upstage_329604", "navercloud_286405"}
    assert res.aggregate["unique_recall"] == 1.0 and res.n_gold == 9
    assert res.to_dict()["split"] == "test"
    assert G.evaluate(perfect_fn, tmp_path, "dev").postings == {}


def test_cli_smoke_and_seal(tmp_path, capsys, monkeypatch):
    d = _make_test_golden(tmp_path)
    monkeypatch.setattr(G, "ours_fns", lambda: (all_unique_fn, None))
    assert run(["--split", "test", "--golden-dir", str(d), "--verbose"]) == 0
    out = capsys.readouterr().out
    assert "봉인" in out and "gold=common" not in out
    assert run(["--split", "test", "--golden-dir", str(d), "--verbose", "--show-test-errors"]) == 0
    assert "gold=common" in capsys.readouterr().out
    assert run(["--split", "test", "--golden-dir", str(d), "--json"]) == 0
    assert '"aggregate"' in capsys.readouterr().out
    assert run(["--golden-dir", str(tmp_path / "nope")]) == 2
