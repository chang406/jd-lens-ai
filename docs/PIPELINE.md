# 자율 개발 파이프라인 설계

이 프로젝트는 사람이 단계마다 확인하지 않고, **총괄 에이전트(오케스트레이터) 1개가 서브에이전트를 만들어 일을 나누고 검증하며** JD-Lens를 배포 가능한 상태까지 만든 결과다. 이 문서는 그 하네스(작업 틀) 자체의 설계와 실행 기록이다.

## 1. 사람이 정한 제약 (eGo, 2026-12-13)

| 제약 | 하네스에서 지키는 방법 |
|---|---|
| 기존 작업은 그대로 두고 별도 브랜치에서만 | 개발 중에는 별도 브랜치에서 작업. push·외부 배포 안 함. 완성 후 사용자가 main으로 채택 |
| 테스트에 API 키를 쓰지 않음 (비용 0) | `src/tests/conftest.py`가 키를 지우고 외부 소켓 연결을 막는다. 서브에이전트 셸에도 키가 없다 |
| 품질 때문에 실제 API가 필요하면 사람에게 묻기 | 실제 API 테스트는 `@pytest.mark.e2e`로만, 기본 실행에서 빠짐 |
| 제출 형식 (PRD/DECISION/README/CLAUDE.md + src/) | 기능 단위로 DECISION.md에 기록, 마지막에 형식 정리 |
| 같은 문제로 3번 넘게 막히면 멈추고 보고 | 총괄이 실패 횟수를 센다 (§6 기록) |

## 2. 역할과 권한

| 역할 | 누가 | 할 수 있는 일 | 할 수 없는 일 |
|---|---|---|---|
| 총괄 (Orchestrator) | 메인 세션 | 설계, 계약(`models.py`) 작성, 작업 분배, 통합, 테스트 판정, **커밋**, 사용자 기기 동기화 | push, main 수정, 실제 API 호출 |
| 구현 (Implementer) | 서브에이전트, 모듈마다 1개 | 배정받은 경로의 파일만 생성·수정, 테스트 작성·실행 | 다른 모듈 파일 수정, `models.py` 수정(필요하면 요청), git 커밋, 골든 라벨 열람(분류기 담당) |
| 리뷰 (Reviewer) | 서브에이전트, 읽기 전용 성격 | 코드 읽기, 테스트 실행, 지적 목록 작성 | 파일 수정 |
| 평가 (Evaluator) | 총괄이 직접 실행 | 골든 평가 스크립트 실행, 결과 기록 | 분류기 튜닝 중 test 셋 열람 |

권한은 서브에이전트에게 주는 작업 지시(브리핑)에 경로 목록과 금지 사항으로 명시하고, 총괄이 결과를 `git diff --stat`으로 확인해 배정 밖 파일이 바뀌었으면 되돌린다.

### 2.1 공정한 평가를 위한 정보 차단
- 골든 라벨 4건 중 **dev = 딥파인·다키클라우드**, **test = 업스테이지·네이버클라우드**.
- 분류기 1차 구현 담당은 골든 라벨을 보지 않는다(blind). 그 결과를 "blind 점수"로 남긴다.
- 튜닝은 dev 라벨만 보고 한다. test 점수는 튜닝이 끝난 뒤 **한 번만** 잰다.
- 초기 프로토타입은 4건 전부로 튜닝되었으므로, 비교표에는 이 차이를 함께 적는다.

## 3. 작업 흐름 (동적)

```
[설계] PRD · 완료 기준 · models.py 계약
   │
[웨이브 1, 병렬]  intake(F1·내 자료)  │  classifier(F2·F3, blind)  │  AI 층(F6~F8 provider)  │  평가 하네스(F12)
   │ 총괄: 통합 · pytest · 커밋
[웨이브 2]  verify(F9) · diagnose/propose/chat(F4·F5·F6) · pipeline · Markdown 리포트
   │ 총괄: 통합 · pytest · blind 골든 점수 · 커밋
[웨이브 3]  웹 서비스(F10·F11) · Dockerfile
   │
[리뷰]  보안 리뷰 · 코드 리뷰 (독립, 병렬) → 지적 반영
   │
[튜닝]  dev 셋으로 분류기 조정 → test 봉인 평가 1회 → 초기 프로토타입 비교
   │
[마감]  문서 정리 (제출 형식) · 최종 커밋 · 사용자 보고
```

웨이브는 고정이 아니다. 통합 테스트가 실패하거나 리뷰 지적이 크면 총괄이 수정 작업을 새로 만들어 다시 돌린다.

## 4. 모듈 계약 (서브에이전트가 맞춰야 하는 함수 시그니처)

```python
# intake/posting.py
def parse_posting(text: str, source_url: str | None = None, title: str | None = None) -> Posting
# intake/fetch.py
def fetch_url(url: str, *, client: httpx.Client | None = None) -> FetchResult   # 실패는 예외 대신 FetchResult.error
# engine/materials.py
def load_materials(text: str) -> Materials
# engine/baseline.py
def load_baseline(name: str = "ai_infra") -> Baseline
# engine/classify.py
def classify(posting: Posting, baseline: Baseline) -> list[SentenceJudgement]
# engine/signals.py
def build_signals(posting: Posting, judgements: list[SentenceJudgement], baseline: Baseline) -> list[Signal]
def score_group(posting, judgements, sent_ids, baseline) -> tuple[int, dict[str, int]]
# engine/diagnose.py · engine/propose.py · engine/chat.py
def diagnose(signals, posting, materials, baseline) -> list[Diagnosis]
def propose(signals, posting, diagnoses, baseline) -> list[Proposal]  # A18: prep_weeks 제거
def answer(question: str, posting: Posting, judgements) -> ChatAnswer
# verify.py
def verify(report: Report, ctx: VerifyContext) -> list[Violation]
# ai/provider.py
class LLMProvider(Protocol): def complete_json(self, *, task: str, system: str, user: str, schema: dict) -> dict
# pipeline.py
def analyze(posting: Posting, materials_text: str | None, options: AnalyzeOptions, provider: LLMProvider | None) -> Report
```

## 5. 비용 관리

| 항목 | 방법 |
|---|---|
| 테스트·개발 중 API 비용 | 0원. 키 제거 + 소켓 차단 하네스 + ReplayProvider 고정 응답 |
| 서비스 운영 비용 | 기본 모드는 LLM 0회. AI 모드는 실행당 상한 `JDLENS_MAX_COST_USD`, 상한에 닿으면 남은 AI 단계를 건너뛰고 엔진 결과로 마감 |
| 서브에이전트(Claude 사용량) | 사용자가 신경 쓰지 않는다고 함. 그래도 웨이브당 병렬 4개 이하, 명세가 분명한 모듈은 가벼운 모델(sonnet), 설계 판단이 큰 모듈은 총괄과 같은 모델 |

## 6. 실행 기록 (2026-12-13, 시각은 KST)

총괄 1개 + 서브에이전트 14개. 모델: 명세가 분명한 모듈은 sonnet, 설계 판단이 큰 모듈·리뷰는 총괄과 같은 모델(opus).

| # | 단계 | 에이전트 (모델) | 맡은 일 | 토큰 | 시간 | 결과 |
|---|---|---|---|---|---|---|
| 0 | 설계 | 총괄 | PRD, 완료 기준, 계약(models.py), 테스트 하네스 | — | — | 커밋 82a4ef2 |
| 1 | 웨이브 1 | intake (sonnet) | 섹션·문장 분리, 안전한 fetch, 내 자료 가림 | 72k | 2분 | 테스트 81개 |
| 2 | 웨이브 1 | classifier (opus) | 기준선·문장 판정·신호 — **골든 라벨 차단(blind)** | 134k | 9분 | blind dev 0.77 / 0.72 |
| 3 | 웨이브 1 | ai-layer (opus) | Provider·비용 계량·ID 포인터 검증·폴백 | 168k | 7분 | 테스트 53개 |
| 4 | 웨이브 1 | evaluator (sonnet) | 텍스트 정렬 채점기, 초기 프로토타입 어댑터 | 71k | 2분 | 초기 프로토타입 숫자 재현 |
| 5 | 웨이브 2 | engine-b (sonnet) | 진단·제안·대화 엔진 | 105k | 3분 | |
| 6 | 웨이브 2 | integrator (opus) | verify·pipeline·Markdown | 155k | 6분 | 통합 이슈 6건 보고 |
| 7 | 웨이브 3 | web (opus) | FastAPI·화면·Docker | 138k | 7분 | 헤드리스 브라우저로 화면 확인 |
| 8 | 수정 | fixer (sonnet) | 통합 이슈 6건 | 80k | 2분 | |
| 9 | 튜닝 | tuner (opus) | **dev만** 보고 분류기·신호 이름 개선 | 176k | 11분 | dev 0.92 / 1.00 |
| 10 | 리뷰 | security reviewer (opus, 읽기 전용) | 증거 스크립트로 공격 재현 | 113k | 10분 | High 3, Medium 2, Low 6 |
| 11 | 리뷰 | code reviewer (opus, 읽기 전용) | 정확성 + Claude API 문서 대조 | 211k | 4분 | High 1, Medium 4, API 차이 7 |
| 12 | 수정 | sec-fixer (opus) | 보안 지적 8건 | 157k | 13분 | 분류 결과 불변 확인 |
| 13 | 수정 | correctness-fixer (opus) | 정확성·API 지적 | 248k | 9분 | |
| — | 평가 | 총괄 | **test 봉인 평가 1회** | — | — | 0.76 / 0.84, C3 실패 (A6) |
| 14 | 수정 | signal-fixer (opus) | 신호 묶기 일반 규칙 (열람 후) | 131k | 5분 | C3 통과, test 0.81 / 0.84 (A7) |
| — | 마감 | 총괄 | 문서 정리, 사용자 기기 브랜치 동기화 | — | — | |

- 서브에이전트 토큰 합계 약 196만. API 비용 0원(실제 Claude API 호출 0회).
- 병렬 실행: 웨이브 1은 4개, 웨이브 2·3은 3개, 리뷰·수정 라운드는 4개·2개를 동시에.
- 같은 문제로 3번 막힌 일은 없었다. 한 번 기준을 못 채운 것(C3)은 원인을 진단해 수정 에이전트를 새로 만들었다.

### 6.1 하네스가 실제로 막은 것
- 리뷰 에이전트의 증거 스크립트: `/api/analyze`에 숫자 12,000자를 보내 워커가 16초 멈추는 것, 리졸버를 속여 127.0.0.1 내부 페이지를 읽어 오는 것을 재현했다. 둘 다 고친 뒤 회귀 테스트가 막는다.
- 정보 차단: 분류기 담당은 골든 라벨을 못 봤고, 튜닝 담당은 dev만 봤다. 그래서 A6의 test 숫자가 "처음 본 공고" 성능으로 의미가 있다.
- 권한: 각 수정 에이전트의 작업 범위를 파일 목록으로 나눠 병렬 수정이 서로 덮어쓰지 않았다. 보안 수정은 분류 결과를 바꾸면 안 된다는 조건을 dev 점수 전후 비교로 확인했다.

### 6.2 다음에 바꿀 점
- 웨이브 2에서 web 에이전트가 pipeline 완성을 기다리며 폴링했다. 계약 단계에서 pipeline 스텁을 먼저 커밋했다면 더 빨랐다.
- test 봉인을 연 뒤 C3를 고쳤으므로 test 숫자가 더는 순수하지 않다. 골든 공고를 더 모아 새 봉인 셋을 만드는 게 다음 평가다.
