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


# ---------------- 튜닝 규칙 (dev 오분류에서 찾은 일반 원인) ----------------

@pytest.mark.parametrize(
    "section,text",
    [
        # 표준 MLOps 용어는 '기준선 밖 기술'이 아니다
        ("duties", "데이터 drift 감지와 모니터링 체계 운영"),
        ("duties", "GitOps 방식으로 배포 자동화 체계를 운영합니다."),
        ("required", "ETL/ELT 파이프라인과 데이터 스키마 설계에 대한 이해"),
        ("preferred", "HPC 환경에서 GPU 클러스터를 운영한 경험"),
        # 모델 수명주기·거버넌스 일반어
        ("duties", "모델 계보와 재현성, 승인 절차 등 거버넌스 체계를 운영합니다."),
        # 배포 위치 나열은 제약이 아니다
        ("duties", "클라우드·온프레미스 환경에서 확장성을 고려한 ML 시스템 설계"),
        ("duties", "On-prem and cloud deployment of ML pipelines"),
        # 도구를 수단으로 쓴 경우는 산출물 제작이 아니다
        ("preferred", "Argo 같은 배포 도구로 릴리스 파이프라인을 표준화한 경험"),
        # 일반 태도·문화 관심
        ("preferred", "자유로운 개발문화에 관심이 있는 분"),
    ],
)
def test_generic_phrases_are_common(bl, section, text):
    j = J(bl, section, text)
    assert j.cls == "common", (j.reason, j.specifics)


def test_onprem_constraint_still_specific(bl):
    # 구분자 없이 이어진 "온프레미스 클라우드"는 실제 제약
    j = J(bl, "preferred", "온프레미스 클라우드에 사내 서비스를 설치해 본 경험")
    assert j.cls == "unique"
    assert "context:온프레미스" in j.specifics


def test_making_into_deliverable_still_counts(bl):
    j = J(bl, "duties", "반복되는 장애 대응 절차를 스크립트로 만들어 팀에 공유합니다.")
    assert any(t.startswith("making:스크립트") for t in j.specifics), j.specifics
    j = J(bl, "duties", "장애 원인을 문서로 남겨 표준화합니다.")
    assert any(t.startswith("making:문서") for t in j.specifics), j.specifics


@pytest.mark.parametrize(
    "text",
    [
        "2025년 현재, 누리랩스는 제조와 물류를 핵심 타겟으로 사업을 넓히고 있습니다.",  # 강조어만
        "고객 문서를 분석해 보고서 작성까지 전 과정을 자동화합니다.",  # 제작 표현만
        "물류 현장의 모든 업무를 디지털로 전환합니다.",  # '업무를'은 요건 단서가 아니다
        "빠르게 성장하는 시장에서 이 여정을 함께할 MLOps 엔지니어를 모십니다.",  # 채용 안내
        "단순한 솔루션이 아니라 산업의 표준을 만드는 회사입니다.",  # 대조 표현만
    ],
)
def test_intro_marketing_is_info(bl, text):
    j = J(bl, "intro", text)
    assert j.cls == "info", (j.reason, j.specifics)


def test_self_praise_is_not_emphasis(bl):
    j = J(bl, "intro", "MLOps 엔지니어는 저희 조직의 핵심 포지션입니다.")
    assert not any(t.startswith("emphasis:") for t in j.specifics)
    assert j.cls != "unique"
    # 진짜 강조는 그대로
    j = J(bl, "duties", "GPU 비용 절감을 핵심 목표로 삼습니다.")
    assert "emphasis:핵심" in j.specifics


def test_contrast_framing_is_value(bl):
    j = J(bl, "preferred", "도구를 많이 아는 것보다 우리 환경에 맞는 운영 방식을 고민하는 분")
    assert j.cls == "unique"
    assert "value:대조" in j.specifics
    j = J(bl, "preferred", "모델을 배포만 하는 것이 아니라 제품 지표까지 연결해서 생각하는 분")
    assert "value:대조" in j.specifics
    # "뿐만 아니라", "만이 아니라"는 단순 나열
    assert "value:대조" not in J(bl, "required", "Python뿐만 아니라 Go도 다룰 수 있는 분").specifics
    assert "value:대조" not in J(bl, "required", "Python만이 아니라 Go도 다룰 수 있는 분").specifics
    # 소개에서 대조 표현이 팀·역할 단서와 함께 있으면 역할 설명
    j = J(bl, "intro", "이 포지션은 모델을 배포만 하는 역할이 아니라, 학습 데이터 흐름 전체를 책임집니다.")
    assert j.cls == "unique"


def test_version_string_is_not_metric(bl):
    j = J(bl, "duties", "v2.1.0 배포 절차를 개선합니다.")
    assert not any(t.startswith("metric:") for t in j.specifics), j.specifics
    j = J(bl, "duties", "추론 비용을 3배 줄이는 것이 목표입니다.")
    assert "metric:3배" in j.specifics


@pytest.mark.parametrize(
    "text",
    [
        "ML Platform Architect 인턴은 사내 학습 플랫폼 운영을 돕습니다.",
        "Senior MLOps Engineer와 Junior Developer가 함께 일합니다.",
        "AI Solutions Specialist, Data Scientist, Product Manager, Tech Lead와 협업",
        "Infra Intern으로 합류하면 GPU 클러스터 운영을 배웁니다.",
    ],
)
def test_job_title_words_are_not_tech(bl, text):
    j = J(bl, "duties", text)
    titles = {"architect", "engineer", "developer", "manager", "scientist", "intern",
              "lead", "senior", "junior", "specialist", "solution", "solutions"}
    assert not any(t.startswith("tech:") and t.split(":", 1)[1].lower() in titles for t in j.specifics)


def test_title_word_does_not_hide_real_tech(bl):
    j = J(bl, "duties", "Solution Architect로서 Kueue 기반 스케줄러를 설계합니다.")
    assert "tech:Kueue" in j.specifics
    assert "tech:Architect" not in j.specifics


def test_intro_making_with_context_is_role_description(bl):
    # 팀이 고객사 환경을 위해 무엇을 만드는지 말하는 소개 문장 = 역할 설명
    j = J(bl, "intro", "여러 고객사 환경에 배포하기 위한 설치 도구와 점검 대시보드를 개발합니다.")
    assert j.cls == "unique"
    assert any(t.startswith("making:") for t in j.specifics)


def test_intro_making_with_direct_is_role_description(bl):
    j = J(bl, "intro", "반복되는 점검 작업을 줄이는 내부 도구를 직접 개발합니다.")
    assert j.cls == "unique"


def test_intro_making_alone_stays_info(bl):
    # 팀·역할·환경 단서도 "직접"도 없는 제작 표현은 회사 홍보
    j = J(bl, "intro", "누리랩스의 솔루션은 문서 검수부터 보고서 작성까지 전 과정을 자동화합니다.")
    assert j.cls == "info"


@pytest.mark.parametrize(
    "text",
    [
        "서비스 DB는 Debezium으로 데이터 웨어하우스에 준실시간 복제하고 있습니다.",  # 기준선에 없는 기술명
        "저희 플랫폼은 폐쇄망 고객사 서버에 학습된 모델을 배포하고 운영합니다.",  # 회사 환경·제약
    ],
)
def test_intro_team_work_is_not_info(bl, text):
    """A61: 소개 섹션이라도 팀이 실제로 하는 일을 말하면 정보로 빼지 않는다."""
    j = J(bl, "intro", text)
    assert j.cls != "info", j.reason


def test_intro_short_slogan_stays_info(bl):
    j = J(bl, "intro", "AI로 더 나은 세상을 만듭니다.")
    assert j.cls == "info", j.reason
