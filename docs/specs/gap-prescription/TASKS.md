# TASKS — 진단을 GAP 처방으로

> 순서대로 한다. 각 단계는 따로 브랜치를 파고, 그 단계가 main에 들어간 뒤 다음 브랜치를 판다(작은 PR, 친구 작업과 충돌 줄이기).
> 공통 규칙: 커밋 이름 `영역: 핵심`(50자, 마침표·AI 공동 작성자 줄 없음). 푸시 전 `pytest`(test_repo_hygiene 포함, 자료 폴더 있는 맥에서). **푸시·PR은 사용자 OK 후.** force-push 금지.

## 0. 시작 (맥)

```bash
cd ~/Developer/jd-lens-ai
git switch main && git pull --ff-only
make test                                   # 출발점이 초록인지
git switch -c feat/required-preferred       # 1단계
mkdir -p docs/specs/gap-prescription
cp <이 폴더의 PRD.md SDD.md RULES.md TASKS.md README.md> docs/specs/gap-prescription/
```

- 이 문서들은 공개 저장소에 넣어도 되게 썼다(이름·원문·개인 기록 없음). 넣기 싫으면 자료 폴더 `notes/specs/`에 두고 브랜치에서는 읽기만 한다.
- 문서를 넣는다면 첫 커밋: `문서: GAP 처방 설계`

---

## 1단계 — 필수/우대 구분 표시 (F13) · 브랜치 `feat/required-preferred`

| # | 작업 | 파일 | 완료 확인 |
|---|---|---|---|
| 1.1 | `Tier` 타입, `Signal.tier`, `RequirementCheck.tier`, `BriefPoint.tier` | `models.py` | 기존 테스트 통과 |
| 1.2 | `engine/tier.py` + 테스트 | 새 파일, `tests/test_tier.py` | 섹션 조합 표 전부 |
| 1.3 | 신호 생성·AI 이름 붙이기 뒤 tier 채우기 | `engine/signals.py`, `pipeline.py` | `test_signals`, `test_pipeline` |
| 1.4 | 공통 요건에 우대 포함, tier, 정렬 | `engine/requirements.py` | `test_requirements` 새 케이스 |
| 1.5 | 한눈에 보기 점 tier | `brief.py` | `test_brief` |
| 1.6 | Markdown 배지 | `report_md.py` | `test_report_md` |
| 1.7 | 화면 배지, 공통 요건 3묶음 (main 먼저 합치기) | `app.js`, `index.html`, `style.css` | `test_web`, 로컬 서버 눈 확인 |
| 1.8 | 골든 4건 섹션 분리 측정 → 자료 폴더 기록 | 자료 폴더 `measurements/` | 숫자를 A54에 |
| 1.9 | DECISION A54, PRD 표에 F13 | `DECISION.md`, `PRD.md` | — |

커밋 예: `분석: 신호 필수·우대 구분` · `분석: 우대 사항 공통 요건 포함` · `화면: 필수·우대 배지` · `문서: 필수·우대 구분 결정`

## 2단계 — 증거 깊이 L1~L5 (F14) · 브랜치 `feat/evidence-depth`

| # | 작업 | 파일 | 완료 확인 |
|---|---|---|---|
| 2.1 | 지어낸 라벨셋 40줄 만들기 (dev 20 / test 20 나눔) | `tests/fixtures/depth_lines.json` | 사용자가 라벨 훑어보기 (규칙과 독립으로 먼저 라벨) |
| 2.2 | `gap_v1.yaml`(깊이 단서 부분), `engine/framework.py` 로더 | 새 파일, `tests/test_framework.py` | 스키마 테스트 |
| 2.3 | `engine/depth.py` | 새 파일, `tests/test_depth.py` | dev 20줄 정확, 연도 제외, 긴 입력 시간 |
| 2.4 | `LineDepth`, `Report.line_depths`, `Diagnosis.depth` | `models.py`, `pipeline.py` | `test_pipeline` |
| 2.5 | V5-b 깊이 대조 | `verify.py` | `test_verify` 통과·실패 |
| 2.6 | 화면 근거 줄 깊이 이름표+단서, Markdown | `app.js`, `style.css`, `report_md.py` | `test_web`, 눈 확인 |
| 2.7 | test 20줄 봉인 측정 1회 (`python -m jdlens.eval depth`) | `eval/` | 정확 ≥ 0.80, ±1 ≥ 0.95, A55에 기록 |

커밋 예: `분석: 내 자료 줄 근거 깊이` · `테스트: 근거 깊이 라벨셋` · `화면: 근거 깊이 이름표` · `평가: 근거 깊이 정확도`

## 3단계 — GAP 처방 + 내장 판정 기준 (F15, F16) · 브랜치 `feat/gap-prescription`

| # | 작업 | 파일 | 완료 확인 |
|---|---|---|---|
| 3.0 | **열린 질문 1~3 사용자 답 받기** (PRD §8) | — | 답을 A56 초안에 |
| 3.1 | 지어낸 진단 사례 16개 (dev 8 / test 8) | `tests/fixtures/gap_cases.json` | 규칙 전에 라벨 |
| 3.2 | `gap_v1.yaml` GAP 부분(유형·뜻·다음 행동 템플릿·버전) | 데이터 파일 | `test_framework` |
| 3.3 | `Diagnosis.gap_type/gap_reason/next_action/next_action_by`, `Report.framework_version` | `models.py` | — |
| 3.4 | `engine/gap.py` (+ `diagnose.py`에서 도우미 공개) | 새 파일, `tests/test_gap.py` | dev 8개, 판정표 칸별 |
| 3.5 | 파이프라인: 판정 확정 뒤 처방 계산 (엔진·AI 두 경로) | `pipeline.py` | `test_pipeline` |
| 3.6 | V5-c·V5-d | `verify.py` | `test_verify`, 엔진 출력 위반 0 |
| 3.7 | 한눈에 보기 "지금 할 일" 정렬 규칙 | `brief.py` | `test_brief` |
| 3.8 | Markdown 요구사항 매칭표 + 판정 기준 줄 | `report_md.py` | `test_report_md` |
| 3.9 | 화면: GAP 칩, 다음 행동(권장), 판정 단서, 한계 한 줄 (기준 버전은 화면에 안 보임) (main 먼저 합치기) | `app.js`, `index.html`, `style.css` | `test_web`, 눈 확인(자료 있음/없음) |
| 3.10 | test 8개 봉인 측정 1회 | `eval/` | ≥ 0.85, A56에 |
| 3.11 | 실사용 확인: 사용자 자료 + 공고 2건 (자료 폴더, 커밋 안 함) | — | "할 일로 읽히는가" 메모 |
| 3.12 | DECISION A56, PRD F15·F16, README 기능 목록 한 줄 | 문서 | — |

커밋 예: `분석: GAP 유형과 다음 행동` · `검증: 처방 일관성 검사` · `화면: GAP 처방 카드` · `문서: GAP 처방 결정`

## 4단계 (P1, 선택) — AI 다음 행동 다듬기 · 제안 연결

| # | 작업 | 확인 |
|---|---|---|
| 4.1 | `DiagnosisDraft.next_action`, 프롬프트, 검사·폴백 | ReplayProvider 고정 응답 테스트 |
| 4.2 | 보강안 최소 버전 기준을 GAP 유형에 맞추기 | `test_propose`, V7 |
| 4.3 | 실제 API 측정 | **사용자 OK + 비용 상한(1회 $0.50, 하루 $5)** 받은 뒤 |

## 후속 후보 (이번 범위 밖, 12/17 결정)

- 공고 여러 건 누적: 반복되는 "없음" 신호와 GAP 유형 집계 (로컬 저장 결정 필요)
- 제안마다 "이 팀이 풀려는 문제 1줄"
- 제안에 "한계와 다음 과제" 칸
- 고쳐 쓰기(F8) After를 Task·Scope·Action·Result 틀로, 수치는 `[채워 넣기]`
- 깊이 블록 상속 (프로젝트 제목 줄 아래 여러 줄)

## 단계별 기록·측정 여부

| 단계 | 개발 기록 | 측정 |
|---|---|---|
| 1 | 함 (필수/우대 구분, 섹션 분리 측정치) | 골든 섹션 정확도 (무료) |
| 2 | 함 | 라벨셋 정확도 (무료) |
| 3 | 함 (핵심 확장) | 라벨셋 정확도 + 실사용 확인 (무료) |
| 4 | 실측할 때만 | 유료, 승인 후 |
