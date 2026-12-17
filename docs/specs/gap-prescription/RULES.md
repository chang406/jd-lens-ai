# 판정 규칙 초안 — 필수/우대, 증거 깊이, GAP 유형

> 모두 결정적 규칙이다. 같은 입력이면 같은 출력. LLM을 쓰지 않는다.
> 단서 사전과 문구는 코드에 박지 않고 `src/jdlens/data/frameworks/gap_v1.yaml`에 둔다(SDD §3). 아래 낱말 목록은 첫 판 초안이며, 라벨셋으로 재고 고친다.
> 정규식은 길이 제한을 둔다(CLAUDE.md §6).

---

## 1. 필수/우대 구분 (tier)

### 1.1 신호의 tier
근거 문장(`Signal.sent_ids`)의 섹션 가운데 우선순위가 가장 높은 것.

| 순위 | 섹션 | tier | 배지 |
|---|---|---|---|
| 1 | required | `required` | 필수 |
| 2 | duties | `duties` | 업무 |
| 3 | preferred | `preferred` | 우대 |
| 4 | intro | `intro` | (없음) |
| 5 | etc | `etc` | (없음) |

- 근거: 필수 문장이 하나라도 끼면 그 신호는 "빠지면 곤란한 것"이다. 업무는 "입사 후 할 일", 필수는 "그 일을 할 최소한의 증명", 우대는 "있으면 앞서는 것".
- 신호 강도 점수(PRD §5.1의 `preferred_only +1`)는 건드리지 않는다. tier는 **표시와 순서**에만 쓴다.

### 1.2 공통 요건 확인(RequirementCheck)의 tier
- 지금 대상: required·duties의 공통 문장. **더한다**: preferred의 공통 문장. 각 항목에 `tier` = 그 문장의 섹션.
- 화면 묶음: "필수 요건" / "주요 업무" / "우대 사항" 순. 각 묶음 안에서 보임·안 보임.

### 1.3 처방 순서
진단 목록과 "지금 할 일" 후보 정렬 키:
1. tier 순위 (required → duties → preferred → intro → etc)
2. 신호 강도 (strong → medium)
3. GAP 우선순위 (knowledge → execution → documentation → validation → 없음) — 빨리 고칠 수 있는 문서 GAP보다 아예 없는 것을 먼저
4. 신호 원래 순서

### 1.4 섹션 분리 측정 (기록만)
- 골든 4건에서 정답 섹션(사람이 본 것)과 `build_posting()` 섹션을 문장 단위로 비교: required↔preferred 혼동 수, etc로 샌 수.
- 결과는 자료 폴더 `measurements/2026-12-section-split.md`. 저장소에는 숫자만(필요하면 README).

---

## 2. 증거 깊이 L1~L5 (줄 단위)

### 2.1 대상 줄
- `is_label_line()`이 참인 줄(소제목·링크·연락처뿐)은 판정 없음(`None`).
- 행동 동사도 학습 단서도 없는 줄(예: "Python, Docker, Kubernetes" 같은 기술 나열)은 `None` + 표시 "나열".
  → 이 줄이 진단 근거로 잡히면 **문서 GAP**의 단서가 된다(§3).

### 2.2 단서 사전 (초안)

| 단서 | 한국어 | 영어 |
|---|---|---|
| `learn` 학습 | 수강, 수료, 이수, 강의, 공부, 학습, 스터디, 자격증, 취득, 독학, 읽고 정리 | course, certificate, certified, studied, learned, completed … course |
| `edu` 교육 과정 | 부트캠프, 교육 과정, 과제, 실습, 튜토리얼, 클론 코딩, 따라 만들, 수업, 팀 과제, 캡스톤(학교) | bootcamp, assignment, tutorial, coursework, homework, clone |
| `build` 행동 | 기존 `_ACTION_KO`/`_ACTION_EN`(만들·개발·구축·구현·배포·자동화 …) | 같음 |
| `own` 독립 | 개인 프로젝트, 사이드 프로젝트, 직접, 스스로, 혼자, 처음부터, 설계부터, 오픈소스 기여 | personal project, side project, from scratch, open-source |
| `users` 사용자 | 사용자, 이용자, 고객, 팀원, 사내, 동료, ○명이 사용, 도입, 채택, 피드백, 출시, 운영 중, 실서비스, 다운로드, 설치, 요청을 받아 | users, customers, adopted, in production, launched, downloads, stars |
| `metric` 실측 | 숫자 + (단축·절감·향상·개선·줄였·늘었·높였·감소·증가·배·%·ms·초·분·시간·건·명·원) 또는 "A → B" 꼴 전후 비교 | number + reduced, improved, cut, increased, x faster, %, ms, p95 |
| `eval` 평가 | 테스트, 테스트셋, 벤치마크, 비교, 정확도, 재현율, 오류 분석, A/B, 검증, 부하 테스트 | test set, benchmark, accuracy, recall, ablation, error analysis, load test |

- 숫자 단서는 연도·날짜(2024, 2024.03, 24.03~24.06)와 기간(3개월)은 빼고 센다.
- `eval`은 L 판정에 직접 쓰지 않고 §3 검증 GAP을 가르는 데 쓴다.

### 2.3 판정 (위에서부터 처음 맞는 것)

| 깊이 | 조건 |
|---|---|
| **L5 실측 성과** | `build` + `metric` (전후 비교나 개선 동사가 숫자와 같은 줄) |
| **L4 사용자 검증** | `build` + `users` |
| **L3 독립 구현** | `build` + `edu` 없음 (또는 `build` + `own`, `edu`가 있어도 `own`이 이긴다) |
| **L2 교육 실습** | `build` + `edu` |
| **L1 학습** | `build` 없음 + `learn` |
| 없음 | 그 밖 (나열, 소개 문장) |

- 예 (지어낸 줄)
  - "부트캠프 팀 과제로 영화 추천 API를 FastAPI로 구현" → L2 (`build`+`edu`)
  - "개인 프로젝트로 GPU 사용률 알림 봇을 만들었다" → L3
  - "사내 연구실 6명이 쓰는 학습 작업 대기열 도구를 만들어 운영" → L4
  - "추론 서버 캐시를 도입해 p95 지연을 820ms에서 310ms로 줄였다" → L5
  - "Kubernetes 공식 문서와 온라인 강의로 학습" → L1
  - "Python, Docker, Kubernetes, MLflow" → 없음(나열)
- 한계(문서에 적어 둔다): 한 줄만 본다. "프로젝트명" 줄 아래 여러 줄로 나눠 적으면 아래 줄의 깊이가 낮게 나올 수 있다. 블록 상속은 후속(라벨셋에서 문제가 크면 그때).

### 2.4 진단의 깊이
`Diagnosis.depth` = 근거 줄(`line_ids`) 깊이의 최댓값. 근거 줄이 없거나 모두 `None`이면 `None`.

---

## 3. GAP 유형 (진단 단위)

### 3.1 입력
- 최종 판정 `verdict` (엔진 또는 AI)
- 근거 줄들의 깊이·단서 (§2)
- 엔진이 근거 줄에 남긴 적중 정보: 핵심 개념이 행동의 **대상**인가(`obj_concepts`), 행동 동사가 있는가(`cue`), 개념만 나오는가(`concepts`)
  → AI 판정이라 엔진 점수가 없는 줄은 `_score_line()`을 그 줄에 다시 돌려 얻는다.

### 3.2 판정표

| verdict | 조건 | gap_type |
|---|---|---|
| missing | 항상 | **knowledge** (지식) |
| partial | 근거 줄 모두 행동 단서 없음 (나열·명사형·개념만) | **documentation** (문서) |
| partial | 행동 단서는 있으나 핵심 개념이 행동의 대상이 아님 (도구로만 씀: "X를 사용해 …") 또는 최고 깊이 ≤ L2 | **execution** (실행) |
| partial | 그 밖 | execution |
| proven | 최고 깊이 ≤ L2 | **execution** (교육 과정 밖에서 직접 만들기) |
| proven | 최고 깊이 = L3 | **validation** (검증) — 열린 질문 1에 따라 표시 강도 결정 |
| proven | 최고 깊이 ≥ L4 | 없음 |
| proven | L3 이상인데 같은 근거 줄에 `eval` 단서 있음 | 없음 (이미 잰 것) |

- partial에서 "문서"와 "실행"이 동시에 맞으면 **문서**를 고른다: 할 일이 더 작고, 사용자가 실제로 해 봤을 가능성을 존중한다.
- 판정 이유(`gap_reason`)를 짧게 남긴다: 예 `"근거 줄 3개 모두 행동 표현이 없음(나열)"`, `"근거 최고 깊이 L2(교육 과정)"`.

### 3.3 다음 행동 문구 (템플릿)

`{key}` = 신호 핵심어(기존 `_Profile.key_terms()` 앞 1~2개, 공고에서 나온 낱말만). `{line}` = 근거 줄 번호.

| 유형 | 다음 행동 (권장) |
|---|---|
| knowledge | "{key}의 공식 문서를 읽고, 작은 실습 하나로 직접 돌려 보세요. 해 본 적이 있다면 자료에 한 줄로 적어 보세요." |
| execution | "{key}{을/를} 대상으로 하는 작은 기능을 처음부터 직접 만들어 보세요. 교육 과정·튜토리얼 밖에서 만든 결과가 필요해요." |
| validation | "{line}번 줄의 결과물에 테스트 입력과 비교표를 붙여 보세요. 무엇이 얼마나 잘 되는지 숫자 하나면 충분해요." |
| documentation | "{line}번 줄을 '무엇을 / 왜 / 어떻게 만들었고 / 결과는'의 한 문장으로 바꾸고, README나 코드 링크를 붙이세요." |

- 템플릿에 들어가는 낱말은 공고·신호 이름·줄 번호뿐이다 → 새 기술명·숫자가 생길 수 없다(V5-d가 지킨다).
- 조사는 기존 `brief.josa()`를 쓴다.

---

## 4. 라벨셋 만들기 (저장소, 지어낸 예시)

- `src/tests/fixtures/depth_lines.json`: 40줄. L1~L5와 없음이 각 5줄 이상. 각 항목 `{text, level, note}`. 실제 이력서·실제 회사 문구 금지(test_repo_hygiene가 22자 이상 실제 문장을 잡는다).
- `src/tests/fixtures/gap_cases.json`: 16개(유형마다 4개 + 없음 몇 개). 각 항목 `{signal_name, posting_sentences[], material_lines[], verdict, expected_gap}`.
- 튜닝은 라벨셋의 절반(dev)만 보고 하고, 나머지 절반(test)은 마지막에 한 번 잰다. 열람 후 수정은 DECISION.md에 "열람 후"로 적는다(기존 A5~A7 방식).
