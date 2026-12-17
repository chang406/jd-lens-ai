"""공통 요건 확인 (engine/requirements.py)과 고유 신호가 없을 때의 파이프라인 — 합성 공고만 쓴다."""
from __future__ import annotations

from datetime import date

from jdlens.engine.baseline import load_baseline
from jdlens.engine.classify import classify
from jdlens.engine.materials import load_materials
from jdlens.engine.requirements import check_requirements
from jdlens.intake.posting import parse_posting
from jdlens.pipeline import COMMON_ONLY_NOTICE, NO_SIGNAL_NOTICE, analyze_text

TODAY = date(2026, 12, 13)

COMMON_POSTING = """\
주요업무
- 컨테이너 기반 서비스 배포 및 운영
- CI/CD 파이프라인 구축
자격요건
- Docker 등 컨테이너 사용 경험
- FastAPI 등 백엔드 API 개발 경험
- Kubernetes 운영 경험
- 원활한 커뮤니케이션 능력
- 관련 경력 3년 이상
"""
MAT = """\
FastAPI로 사내 검색 API 서버를 만들었습니다
Docker 이미지로 서비스를 배포했습니다
대학 동아리 회장
"""


def _checks(posting_text: str, mat: str):
    bl = load_baseline()
    p = parse_posting(posting_text)
    js = classify(p, bl)
    return p, check_requirements(p, js, load_materials(mat), bl)


def test_found_and_not_found_with_lines():
    p, cs = _checks(COMMON_POSTING, MAT)
    by = {p.text_of(c.sent_id): c for c in cs}
    docker = by["Docker 등 컨테이너 사용 경험"]
    assert docker.status == "found" and docker.item == "컨테이너" and docker.line_ids == [2]
    api = by["FastAPI 등 백엔드 API 개발 경험"]
    assert api.status == "found" and 1 in api.line_ids
    k8s = by["Kubernetes 운영 경험"]
    assert k8s.status == "not_found" and k8s.line_ids == []
    # 자격 요건을 먼저 보인다
    assert cs[0].sent_id.startswith("required-")
    assert any(c.sent_id.startswith("duties-") for c in cs)


def test_soft_and_gate_sentences_are_skipped():
    p, cs = _checks(COMMON_POSTING, MAT)
    texts = {p.text_of(c.sent_id) for c in cs}
    assert "원활한 커뮤니케이션 능력" not in texts  # 태도 항목만
    assert "관련 경력 3년 이상" not in texts  # 걸림 조건으로 따로 보인다


def test_line_ids_exist_and_deterministic():
    p, cs = _checks(COMMON_POSTING, MAT)
    ids = {ln.line_id for ln in load_materials(MAT).lines}
    for c in cs:
        assert set(c.line_ids) <= ids
        assert (c.status == "found") == bool(c.line_ids)
    assert cs == _checks(COMMON_POSTING, MAT)[1]


def test_zero_signal_posting_still_uses_materials():
    """회귀(검토): 고유 신호가 0개여도 내 자료는 공통 요건 기준으로 확인되고, 이유가 안내된다."""
    r = analyze_text(COMMON_POSTING, materials_text=MAT, today=TODAY)
    assert not r.signals and not r.proposals
    assert r.requirement_checks and any(c.status == "found" for c in r.requirement_checks)
    assert r.notices[:2] == [NO_SIGNAL_NOTICE, COMMON_ONLY_NOTICE]
    assert any(g.kind == "experience" and g.years == 3 for g in r.gates)
    # 자료가 없으면 요건 확인도, 공통 요건 안내도 없다
    r2 = analyze_text(COMMON_POSTING, today=TODAY)
    assert r2.requirement_checks == [] and COMMON_ONLY_NOTICE not in r2.notices


def test_reverify_drops_bad_requirement_lines():
    from jdlens.pipeline import reverify

    r = analyze_text(COMMON_POSTING, materials_text=MAT, today=TODAY)
    bad = r.model_copy(deep=True)
    target = next(c for c in bad.requirement_checks if c.status == "found")
    target.line_ids = [99]
    out = reverify(bad)
    assert target.sent_id not in {c.sent_id for c in out.requirement_checks}
    assert any(v.rule == "V5" and v.item_id == f"요건확인:{target.sent_id}" for v in out.excluded)


def test_generic_keyword_alone_does_not_count_as_found():
    from jdlens.engine.baseline import load_baseline
    from jdlens.engine.classify import classify
    from jdlens.engine.materials import load_materials
    from jdlens.engine.requirements import check_requirements
    from jdlens.intake.posting import parse_posting

    posting = parse_posting("[자격 요건]\n- 데이터·모델 버전과 폐기 시점을 관리한 경험\n- Docker 등 컨테이너 사용 경험")
    bl = load_baseline()
    checks = check_requirements(posting, classify(posting, bl), load_materials("- 데이터 전처리 스크립트 작성\n- Docker로 배포"), bl)
    by_text = {posting.text_of(c.sent_id): c for c in checks}
    versioning = [c for t, c in by_text.items() if "폐기 시점" in t]
    assert versioning and versioning[0].status == "not_found"
    docker = [c for t, c in by_text.items() if "Docker" in t]
    assert docker and docker[0].status == "found"


def test_github_link_alone_is_not_git_experience():
    """깃허브 주소만으로 'Git 협업 경험이 보인다'고 하지 않는다 (A47)."""
    from jdlens.engine.baseline import load_baseline
    from jdlens.engine.classify import classify
    from jdlens.engine.materials import load_materials
    from jdlens.engine.requirements import check_requirements
    from jdlens.intake.posting import parse_posting

    posting = parse_posting("[자격 요건]\n- Git을 사용해 동료와 협업한 경험")
    bl = load_baseline()
    js = classify(posting, bl)

    def status(mat: str) -> list[str]:
        return [c.status for c in check_requirements(posting, js, load_materials(mat), bl)]

    assert status("GITHUB\ngithub.com/someone\nhttps://github.com/someone/repo") == ["not_found"]
    assert status("GITHUB\nGit 브랜치 전략을 정해 팀원과 코드 리뷰를 했습니다") == ["found"]


PREF_POSTING = """\
주요업무
- CI/CD 파이프라인 구축
자격요건
- Docker 등 컨테이너 사용 경험
우대사항
- Kubernetes 운영 경험
- Terraform 사용 경험
"""


def test_preferred_common_sentences_are_checked_with_tier():
    """우대 사항의 공통 문장도 따로 묶어 본다 (F13). 순서는 필수 → 업무 → 우대."""
    p, cs = _checks(PREF_POSTING, MAT)
    sec = {s.sent_id: s.section for s in p.sentences}
    assert all(c.tier == sec[c.sent_id] for c in cs)
    tiers = [c.tier for c in cs]
    assert "preferred" in tiers and "required" in tiers
    rank = {"required": 0, "duties": 1, "preferred": 2}
    assert [rank[t] for t in tiers] == sorted(rank[t] for t in tiers)
    k8s = next(c for c in cs if p.text_of(c.sent_id) == "Kubernetes 운영 경험")
    assert k8s.tier == "preferred" and k8s.status == "not_found"


def test_without_preferred_section_no_preferred_checks():
    _, cs = _checks(COMMON_POSTING, MAT)
    assert cs and all(c.tier in ("required", "duties") for c in cs)
