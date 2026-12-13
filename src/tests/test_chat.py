from __future__ import annotations

from pathlib import Path

import pytest

from jdlens.engine.baseline import load_baseline
from jdlens.engine.chat import answer, retrieve
from jdlens.engine.classify import classify
from jdlens.intake.posting import parse_posting

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def ctx():
    bl = load_baseline()
    p = parse_posting((FIX / "posting_synthetic_a.txt").read_text(encoding="utf-8"))
    return p, classify(p, bl)


@pytest.fixture(scope="module")
def ctx_b():
    bl = load_baseline()
    p = parse_posting((FIX / "posting_synthetic_b.txt").read_text(encoding="utf-8"))
    return p, classify(p, bl)


def test_found_with_existing_ids(ctx):
    p, js = ctx
    a = answer("Terraform 경험이 필요한가요?", p, js)
    assert a.found and 1 <= len(a.sent_ids) <= 3
    assert set(a.sent_ids) <= p.ids()
    assert a.sent_ids[0] == next(s.sent_id for s in p.sentences if "Terraform" in s.text)
    assert a.answered_by == "engine"
    assert "Terraform 사용 경험" not in a.answer  # 문장 본문 미포함


def test_not_found(ctx):
    p, js = ctx
    a = answer("연봉이 얼마인가요?", p, js)
    assert not a.found and a.sent_ids == []
    assert a.answer.startswith("공고에서 관련 내용을 찾지 못했어요")


def test_intent_sections(ctx):
    p, js = ctx
    sec = {s.sent_id: s.section for s in p.sentences}
    ids = retrieve("우대 사항이 뭐예요?", p, js)
    assert ids and sec[ids[0]] == "preferred"
    ids = retrieve("주요 업무는 뭐예요?", p, js)
    assert ids and sec[ids[0]] == "duties"
    ids = retrieve("자격 요건 알려줘", p, js)
    assert ids and sec[ids[0]] == "required"
    ids = retrieve("어떤 팀이에요?", p, js)
    assert ids and sec[ids[0]] == "intro"
    ids = retrieve("기술 스택이 뭐야?", p, js)
    assert ids and all(sec[i] in ("duties", "required", "preferred") for i in ids)


def test_english_question(ctx_b):
    p, js = ctx_b
    a = answer("Do you care about cost per request?", p, js)
    assert a.found and set(a.sent_ids) <= p.ids()


def test_k_and_determinism(ctx):
    p, js = ctx
    r1 = retrieve("자동화 스크립트로 장애를 표준화하나요?", p, js, k=2)
    assert len(r1) <= 2 and r1 == retrieve("자동화 스크립트로 장애를 표준화하나요?", p, js, k=2)
    assert answer("우대 사항", p, js) == answer("우대 사항", p, js)
    assert retrieve("우대", p, None)  # judgements 없이도 동작
