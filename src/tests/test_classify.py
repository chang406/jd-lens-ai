"""F2 문장 판정 테스트. 문장은 모두 직접 지어낸 합성 문장이다."""
from __future__ import annotations

import pytest

from jdlens.engine.baseline import Baseline, compile_keyword, load_baseline
from jdlens.engine.classify import classify, judge_sentence
from jdlens.models import Posting, Sentence


@pytest.fixture(scope="module")
def bl() -> Baseline:
    return load_baseline()


def J(bl: Baseline, section: str, text: str):
    return judge_sentence(Sentence(sent_id=f"{section}-1", section=section, text=text), bl)


# ---------------- 기준선 ----------------

def test_load_baseline_has_content(bl):
    assert bl.name == "ai_infra"
    assert len(bl.common_items) >= 20
    assert "python" in {k for ci in bl.common_items for k in ci.keywords}
    assert load_baseline() is bl  # 캐시


def test_load_baseline_rejects_bad_name():
    with pytest.raises(ValueError):
        load_baseline("../etc")
    with pytest.raises(FileNotFoundError):
        load_baseline("no_such_baseline")


def test_word_boundary_english(bl):
    assert compile_keyword("git").search("git 사용 경험")
    assert compile_keyword("git").search("experience with git.")
    assert not compile_keyword("git").search("digital transformation")
    assert not compile_keyword("ml").search("html 마크업")
    assert compile_keyword("python").search("python을 다룰 줄 아는 분")
    assert compile_keyword("pipeline").search("ci pipelines")  # 복수형
    assert compile_keyword("collaborat*").search("strong collaboration skills")
    assert "Git" not in bl.match_common("Familiarity with digital transformation projects")
    assert "Git" in bl.match_common("Git 사용에 익숙한 분")


def test_korean_substring(bl):
    assert compile_keyword("쿠버네티스").search("쿠버네티스를 운영")
    assert "Kubernetes" in bl.match_common("쿠버네티스 환경에서 서비스를 운영한 경험")


# ---------------- info ----------------

@pytest.mark.parametrize(
    "section,text",
    [
        ("etc", "연봉은 회사 내규에 따라 협의 후 결정됩니다."),
        ("etc", "최신 GPU 장비와 맥북을 지원합니다."),
        ("etc", "서류 전형 > 1차 면접 > 2차 면접 > 처우 협의"),
        ("etc", "국가보훈대상자 및 장애인은 관련 법령에 따라 우대합니다."),
        ("etc", "Remote friendly, flexible hours"),
        ("etc", "정규직, 서울 강남구"),
        ("intro", "저희는 2019년에 설립되어 누적 200억 원의 투자를 유치한 AI 스타트업입니다."),
        ("intro", "We are a Series B company backed by leading investors."),
        ("intro", "국내 최고의 언어 기술로 기업의 일하는 방식을 바꾸고 있습니다."),
        ("duties", "[주요 업무]"),
        ("required", "자격요건"),
        ("required", "## Requirements"),
        ("preferred", "• 유연 근무"),
    ],
)
def test_info(bl, section, text):
    j = J(bl, section, text)
    assert j.cls == "info", j.reason
    assert j.reason.startswith("정보")


# ---------------- common ----------------

@pytest.mark.parametrize(
    "section,text",
    [
        ("required", "Python 개발 경험"),
        ("required", "Docker, Kubernetes 사용 경험"),
        ("required", "Linux 환경에 대한 이해"),
        ("required", "Kubernetes 환경에서 서비스를 운영해 본 경험 3년 이상"),
        ("required", "CI/CD 파이프라인 구축 경험"),
        ("required", "원활한 커뮤니케이션 능력"),
        ("required", "새로운 기술을 빠르게 배우는 분"),
        ("required", "컴퓨터공학 또는 관련 전공 학사 이상"),
        ("required", "쉘 스크립트 작성에 능숙한 분"),  # 일반 역량: 제작으로 세지 않음
        ("required", "AWS, GCP 등 퍼블릭 클라우드 사용 경험"),
        ("required", "자료구조와 알고리즘 등 CS 기초 지식"),
        ("duties", "대규모 GPU 클러스터 운영 및 모니터링"),
        ("duties", "MLOps 파이프라인 설계 및 구축"),
        ("duties", "모델 서빙 인프라 개발 및 운영"),
        ("required", "3+ years of Python"),
        ("required", "Experience operating Kubernetes clusters in production"),
        ("required", "Excellent communication and collaboration skills"),
        ("duties", "Maintain CI/CD pipelines and monitoring for ML services"),
    ],
)
def test_common(bl, section, text):
    j = J(bl, section, text)
    assert j.cls == "common", j.reason
    assert j.matched_items
    assert j.specifics == []


# ---------------- unique ----------------

@pytest.mark.parametrize(
    "section,text,tag",
    [
        ("duties", "Kueue 기반 큐잉으로 GPU 활용률을 높이는 스케줄링 설계", "tech:Kueue"),
        ("duties", "폐쇄망 고객사 환경에 온프레미스로 LLM 솔루션을 설치하고 운영합니다.", "context:폐쇄망"),
        ("duties", "Keycloak 연동 SSO 및 멀티 테넌트 권한 체계 구축", "tech:Keycloak"),
        ("duties", "학습 작업 실패 원인을 자동으로 분류하는 내부 도구를 개발합니다.", "making:도구+개발"),
        ("duties", "GPU 활용률을 30% 이상 끌어올리는 것이 목표입니다.", "metric:30%"),
        ("required", "Slurm과 InfiniBand 기반 HPC 클러스터 운영 경험", "tech:InfiniBand"),
        ("preferred", "Ray를 활용한 분산 학습 경험", "tech:Ray"),
        ("required", "Python은 반드시 능숙하게 다룰 수 있어야 합니다.", "emphasis:반드시"),
        ("preferred", "Experience with Slurm or other HPC schedulers", "tech:Slurm"),
        ("duties", "Build an internal dashboard that shows cost per model", "making:dashboard+build"),
        ("preferred", "사내 교육 자료를 만들어 본 분", "making:교육 자료+만들"),
    ],
)
def test_unique(bl, section, text, tag):
    j = J(bl, section, text)
    assert j.cls == "unique", j.reason
    assert tag in j.specifics, j.specifics
    assert j.reason.startswith("고유")


def test_unique_even_with_common_keyword(bl):
    j = J(bl, "duties", "Kueue 기반 큐잉으로 GPU 활용률을 높이는 스케줄링 설계")
    assert "GPU" in j.matched_items
    assert j.cls == "unique"


def test_known_tech_is_not_specific(bl):
    j = J(bl, "required", "Prometheus, Grafana 기반 모니터링 구축 경험")
    assert j.cls == "common"
    assert not any(t.startswith("tech:") for t in j.specifics)


def test_intro_role_sentence_not_info(bl):
    j = J(
        bl,
        "intro",
        "저희 팀은 문제를 해결하고 → 자동화하고 → 표준화해서 → 제품 개선으로 잇는 흐름을 가장 중요하게 생각합니다.",
    )
    assert j.cls == "unique"
    assert "emphasis:가장" in j.specifics


def test_intro_team_description_with_work_is_not_info(bl):
    j = J(bl, "intro", "플랫폼팀은 사내 모든 모델의 학습과 서빙 인프라를 책임집니다.")
    assert j.cls in ("common", "unique")


def test_english_mode_ignores_plain_words(bl):
    j = J(bl, "duties", "Operate GPU serving clusters across two regions")
    assert not any(t.startswith("tech:") for t in j.specifics)


def test_classify_keeps_order_and_ids(bl):
    p = Posting(
        sentences=[
            Sentence(sent_id="intro-1", section="intro", text="저희는 설립 5년 차 AI 회사입니다."),
            Sentence(sent_id="duties-1", section="duties", text="Kueue 기반 GPU 스케줄링 설계"),
            Sentence(sent_id="required-1", section="required", text="Python 개발 경험"),
            Sentence(sent_id="etc-1", section="etc", text="연차 15일, 점심 식대 제공"),
        ]
    )
    js = classify(p, bl)
    assert [j.sent_id for j in js] == ["intro-1", "duties-1", "required-1", "etc-1"]
    assert [j.cls for j in js] == ["info", "unique", "common", "info"]
    assert all(j.reason for j in js)


def test_deterministic(bl):
    p = Posting(
        sentences=[
            Sentence(sent_id=f"duties-{i}", section="duties", text=t)
            for i, t in enumerate(
                ["폐쇄망 고객사 환경 구축", "모델 서빙 인프라 운영", "Ray 기반 학습 도구 개발"], start=1
            )
        ]
    )
    a = [j.model_dump() for j in classify(p, bl)]
    b = [j.model_dump() for j in classify(p, bl)]
    assert a == b
