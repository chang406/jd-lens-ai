"""증거 깊이 (F14, engine/depth.py, engine/framework.py) — 지어낸 예시 줄만 쓴다. test 절반은 여기서 보지 않는다."""
from __future__ import annotations

import time
from datetime import date
from pathlib import Path

import pytest
import yaml

from jdlens.engine.depth import cue_words, depth_note, depths, line_depth, max_depth, with_depth
from jdlens.engine.framework import Framework, load_framework
from jdlens.engine.materials import load_materials
from jdlens.eval.depth_eval import load_lines, run, score
from jdlens.models import Diagnosis, LineDepth
from jdlens.pipeline import analyze_text, reverify
from jdlens.report_md import DEPTH_GUIDE_LEAD, DEPTH_GUIDE_TITLE, DEPTH_LIMIT_NOTE, to_markdown
from jdlens.verify import VerifyContext, verify

FIX = Path(__file__).parent / "fixtures"
STATIC = Path(__file__).parents[1] / "jdlens" / "web" / "static"
TODAY = date(2026, 12, 13)
MAT = (
    "기술 스택\n"
    "Python, Docker, Kubernetes, MLflow\n"
    "부트캠프 팀 과제로 GPU 모니터링 대시보드를 구현했습니다\n"
    "사내 연구실 6명이 쓰는 학습 작업 대기열 도구를 만들어 운영했습니다\n"
    "Kubernetes 클러스터 장애 대응 문서를 작성했습니다\n"
)
DEV = load_lines("dev")


# ---------------------------------------------------------------- 기준 파일

def test_framework_loads_with_all_labels():
    fw = load_framework()
    assert fw.version == "gap_v1"
    assert [fw.depth_label(n) for n in (1, 2, 3, 4, 5)] == [
        "L1 학습", "L2 교육 실습", "L3 독립 구현", "L4 사용자 검증", "L5 실측 성과"]
    assert fw.depth_label(None) == ""
    assert load_framework() is fw  # 한 번만 읽는다


def _raw() -> dict:
    path = Path(__file__).parents[1] / "jdlens" / "data" / "frameworks" / "gap_v1.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("breaker", [
    lambda d: d["depth"]["labels"].pop(5),
    lambda d: d["depth"]["meanings"].pop(1),
    lambda d: d["depth"]["cues"].pop("learn"),
    lambda d: d["depth"]["cues"].update(extra=["x"]),
    lambda d: d["depth"]["cues"]["edu"].append("가" * 31),
    lambda d: d.update(version="GAP v1!"),
])
def test_framework_schema_rejects_bad_files(breaker):
    data = _raw()
    breaker(data)
    with pytest.raises(ValueError):
        Framework.model_validate(data)


def test_framework_name_is_checked():
    with pytest.raises(ValueError):
        load_framework("../secrets")
    with pytest.raises(FileNotFoundError):
        load_framework("gap_v999")


# ---------------------------------------------------------------- 줄 깊이

@pytest.mark.parametrize("ln", DEV, ids=[f"#{ln['id']}-L{ln['level']}" for ln in DEV])
def test_dev_lines(ln):
    assert line_depth(ln["id"], ln["text"]).level == ln["level"]


def test_labelset_shape():
    every = load_lines("all")
    assert len(every) == 40 and len(DEV) == 20
    for level in (1, 2, 3, 4, 5, None):
        assert sum(1 for ln in every if ln["level"] == level) >= 5


@pytest.mark.parametrize("text, level", [
    ("2024년 3월부터 2025년 2월까지 배치 스케줄러를 개선", 3),    # 연도·날짜는 잰 숫자가 아니다
    ("3개월 동안 4명이 함께 쇼핑몰 백엔드를 개발", 3),            # 기간·인원도 아니다
    ("Python 3.11로 마이그레이션해 성능 개선", 3),                 # 버전 숫자
    ("응답 속도를 3배 높였다", 5),
    ("오류율을 12%에서 3%로 줄였다", 5),
    ("사용자 인증 기능을 구현", 3),                                # '사용자'라는 낱말만으로는 쓰임의 근거가 아니다
    ("부트캠프 과제였지만 설계부터 직접 구현", 3),                 # 직접 한 표현이 교육 맥락을 이긴다
    ("Kubernetes 강의를 듣고 실습 클러스터를 구축", 2),            # 배우는 맥락에서 만든 것
    ("부트캠프 6개월 과정 수료", 1),
    ("딥러닝 모델 학습 및 추론", None),                            # '모델 학습'은 공부가 아니다
])
def test_rule_edges(text, level):
    assert line_depth(1, text).level == level


def test_label_and_listing_lines_have_no_level():
    label, listing, intro = (line_depth(1, t) for t in ("기술 스택", "Python, Docker, Kubernetes", "꼼꼼한 성격입니다"))
    assert (label.level, label.listing) == (None, False)
    assert (listing.level, listing.listing) == (None, True)
    assert (intro.level, intro.listing) == (None, False)


def test_cues_are_text_from_the_line():
    for ln in DEV:
        for word in cue_words(line_depth(ln["id"], ln["text"])):
            assert word.lower() in ln["text"].lower()
    ld = line_depth(3, "부트캠프 팀 과제로 영화 추천 API를 FastAPI로 구현")
    assert ld.cues == ["edu:부트캠프", "build:구현"]
    assert depth_note(ld) == "L2 교육 실습 · 단서: '부트캠프', '구현'"
    assert depth_note(LineDepth(line_id=1)) == "" and depth_note(None) == ""


def test_same_input_same_output_and_long_input_is_fast():
    assert line_depth(1, DEV[3]["text"]) == line_depth(1, DEV[3]["text"])
    hard = ["1" * 50_000, "1에서 " * 10_000, "from 1" * 10_000, "9명이 " + "가 " * 20_000, "a,b/" * 20_000]
    start = time.perf_counter()
    for text in hard:
        line_depth(1, text)
    assert time.perf_counter() - start < 1.0


def test_max_depth_and_with_depth():
    lds = depths(load_materials(MAT))
    assert [d.level for d in lds] == [None, None, 2, 4, 3]
    assert max_depth([3, 5], lds) == 3 and max_depth([2], lds) is None and max_depth([], lds) is None
    assert max_depth([99], lds) is None
    d = with_depth([Diagnosis(signal_id="S1", verdict="proven", line_ids=[3, 4], depth=1)], lds)[0]
    assert d.depth == 4


# ---------------------------------------------------------------- 평가 명령

def test_eval_dev_meets_targets(capsys):
    res = score(DEV)
    assert res["exact_rate"] >= 0.80 and res["within_one_rate"] >= 0.95
    assert run(["--split", "dev"]) == 0
    assert "정확히 맞춤" in capsys.readouterr().out


def test_eval_scores_within_one():
    res = score([{"id": 1, "text": "개인 프로젝트로 알림 봇을 만들었다", "level": 4},
                 {"id": 2, "text": "기술 스택", "level": 1}])
    assert (res["exact"], res["within_one"]) == (0, 1)


def test_eval_hides_test_error_text(capsys):
    assert run(["--split", "test"]) == 0
    out = capsys.readouterr().out
    assert not any(ln["text"] in out for ln in load_lines("test"))


# ---------------------------------------------------------------- 파이프라인·검증·표시

@pytest.fixture(scope="module")
def report():
    text = (FIX / "posting_synthetic_a.txt").read_text(encoding="utf-8")
    return analyze_text(text, materials_text=MAT, today=TODAY)


def test_pipeline_fills_depths(report):
    assert [d.level for d in report.line_depths] == [None, None, 2, 4, 3]
    with_lines = [d for d in report.diagnoses if d.line_ids]
    assert with_lines
    for d in report.diagnoses:
        assert d.depth == max_depth(d.line_ids, report.line_depths)
    assert report.excluded == []


def test_no_materials_no_depths():
    text = (FIX / "posting_synthetic_a.txt").read_text(encoding="utf-8")
    r = analyze_text(text, today=TODAY)
    assert r.line_depths == [] and r.diagnoses == []


def test_v5_flags_depth_that_does_not_match_lines(report):
    ctx = VerifyContext(posting=report.posting, judgements=report.judgements, materials=report.materials, today=TODAY)
    assert verify(report, ctx) == []
    d = next(d for d in report.diagnoses if d.line_ids)
    wrong = 5 if d.depth != 5 else 1
    bad = report.model_copy(update={"diagnoses": [
        x.model_copy(update={"depth": wrong}) if x is d else x for x in report.diagnoses]})
    found = verify(bad, ctx)
    assert [(v.rule, v.item_id) for v in found] == [("V5", f"진단:{d.signal_id}")]
    assert "증거 깊이" in found[0].reason
    # 깊이를 안 붙인 진단(예전 결과)은 위반이 아니다
    blank = report.model_copy(update={"diagnoses": [x.model_copy(update={"depth": None}) for x in report.diagnoses]})
    assert verify(blank, ctx) == []


def test_reverify_recomputes_depths(report):
    d = next(d for d in report.diagnoses if d.line_ids)
    tampered = report.model_copy(deep=True)
    tampered.line_depths = [LineDepth(line_id=ld.line_id, level=5, cues=["metric:999%"]) for ld in report.line_depths]
    tampered.diagnoses = [x.model_copy(update={"depth": 5}) for x in tampered.diagnoses]
    again = reverify(tampered)
    assert again.line_depths == report.line_depths
    assert next(x for x in again.diagnoses if x.signal_id == d.signal_id).depth == d.depth


def test_markdown_shows_depth_and_limit(report):
    md = to_markdown(report)
    shown = {i for d in report.diagnoses for i in d.line_ids}
    for ld in report.line_depths:
        if ld.line_id in shown and ld.level is not None:
            assert f"증거 깊이: {depth_note(ld)}" in md
    assert any(ld.level for ld in report.line_depths if ld.line_id in shown)
    assert DEPTH_LIMIT_NOTE in md and DEPTH_GUIDE_TITLE in md
    for label, meaning in load_framework().depth_guide():
        assert f"- {label}: {meaning}" in md
    assert "gap_v1" not in md  # 기준 버전은 내부 기록용
    assert DEPTH_LIMIT_NOTE not in to_markdown(analyze_text(
        (FIX / "posting_synthetic_a.txt").read_text(encoding="utf-8"), today=TODAY))


def test_screen_has_depth_labels():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    fw = load_framework()
    for level in (1, 2, 3, 4, 5):
        assert f'"{fw.depth_label(level)}"' in js
    for _, meaning in fw.depth_guide():
        assert f'"{meaning}"' in js  # 화면의 뜻은 기준 파일과 같은 글이다
    assert DEPTH_GUIDE_TITLE in js and DEPTH_GUIDE_LEAD in js
    assert DEPTH_LIMIT_NOTE in js and "line_depths" in js
    assert "gap_v1" not in js
    assert ".depth-tag" in (STATIC / "style.css").read_text(encoding="utf-8")
