# SDD — 진단을 GAP 처방으로

> PRD: `PRD.md` (F13~F16) · 규칙: `RULES.md` · 작업: `TASKS.md`
> 기준 코드: 공개 저장소 main `9d14adb` (2026-12-17). 작업 시작 시 main이 앞서 있으면 이 문서의 파일·줄 위치를 다시 확인한다.

---

## 1. 바뀌는 흐름

```
intake ─▶ classify ─▶ signals ─▶ [tier 붙이기] ─┬─▶ diagnose ─▶ [깊이·GAP·다음 행동] ─▶ propose ─▶ verify(V5-b~d) ─▶ brief / report_md / 화면
                                                 └─▶ requirements(우대 포함, tier)
내 자료 ─▶ load_materials ─▶ [줄 깊이 L1~L5] ────────┘
```

- 새 단계는 모두 `engine/` 안의 순수 함수다. 네트워크·LLM·현재 시각 없음.
- AI 모드에서 `ai_diagnose`가 판정을 바꾸면, **판정이 정해진 뒤에** 코드가 깊이·GAP·다음 행동을 다시 계산한다(`pipeline.py`의 진단 확정 지점 한 곳).

## 2. 데이터 계약 (`models.py`) — 바꾸면 DECISION.md에 A54~A56

```python
Tier = Literal["required", "duties", "preferred", "intro", "etc"]
GapType = Literal["knowledge", "execution", "validation", "documentation"]
Depth = Literal[1, 2, 3, 4, 5]

class Signal(BaseModel):
    ...
    tier: Tier = "etc"                      # F13. 코드가 sent_ids 섹션으로 정한다 (RULES §1.1)

class RequirementCheck(BaseModel):
    ...
    tier: Tier = "required"                 # F13. 문장 섹션

class LineDepth(BaseModel):                 # F14
    line_id: int
    level: Depth | None                     # None = 판정 없음(나열·소개)
    cues: list[str] = []                    # 걸린 단서 태그. 예: ["build:만들", "users:팀원"] — 내 자료 글자 그대로만
    listing: bool = False                   # 행동·학습 단서 없는 기술 나열 줄

class Diagnosis(BaseModel):
    ...                                     # 기존 필드 그대로 (gap 문장도 유지)
    depth: Depth | None = None              # F14. 근거 줄 최고 깊이
    gap_type: GapType | None = None         # F15
    gap_reason: str = ""                    # F15. 판정 이유 한 줄 (코드 문장)
    next_action: str = ""                   # F15. 다음 행동 (권장) 한 문장
    next_action_by: Literal["engine", "ai"] = "engine"

class Report(BaseModel):
    ...
    line_depths: list[LineDepth] = []       # F14. 응답에만, 저장 안 함 (materials와 같은 취급)
    framework_version: str = ""             # F16. 예: "gap_v1". 내부 기록용, 화면·Markdown에 안 보임
```

- 모두 기본값이 있어 예전 JSON·테스트 고정 응답이 깨지지 않는다.
- `LineDepth.cues`의 값은 내 자료 줄에 실제로 있는 글자만(코드가 줄에서 찾은 낱말). 인용 원칙(A2)과 같은 성격.
- `Brief`/`BriefPoint`: `BriefPoint.tier` 추가. `next_action`은 아래 §6 규칙으로.

## 3. 기준 파일 (`src/jdlens/data/frameworks/gap_v1.yaml`, F16)

```yaml
version: "gap_v1"
date: "2026-12"
tiers: {required: 1, duties: 2, preferred: 3, intro: 4, etc: 5}
depth:
  cues:
    learn: [수강, 수료, 이수, ...]
    edu: [부트캠프, 교육 과정, 과제, ...]
    own: [...]
    users: [...]
    metric_units: [...]
    eval: [...]
gap:
  priority: [knowledge, execution, documentation, validation]
  labels: {knowledge: "지식 GAP", ...}
  meaning: {knowledge: "자료에 이 개념이 아직 안 보여요.", ...}
  next_action: {knowledge: "{key}의 공식 문서를 ...", ...}
```

- 로더는 `engine/baseline.py`의 YAML 로딩 방식을 따른다(한 번 읽고 캐시, 스키마 검사 실패 시 시작 실패).
- 출처 메타는 두지 않는다. JD-Lens 내장 기준이다 (PRD §5.1). 기준을 만든 배경 메모는 자료 폴더에만.

## 4. 모듈

| 파일 | 상태 | 할 일 |
|---|---|---|
| `engine/tier.py` | 새로 | `signal_tier(signal) -> Tier`, `section_tier(section) -> Tier`, `tier_rank(t) -> int`. 순수 함수 |
| `engine/signals.py` | 고침 | 신호를 만든 뒤(엔진·AI 이름 붙이기 모두) `tier` 채우기. AI가 묶음을 바꾸면 다시 계산 |
| `engine/requirements.py` | 고침 | `SECTIONS`에 preferred 추가, `tier` 채우기, 정렬 required → duties → preferred |
| `engine/depth.py` | 새로 | `line_depth(text, fw) -> LineDepth`, `depths(materials, fw) -> list[LineDepth]`. RULES §2 |
| `engine/gap.py` | 새로 | `classify_gap(diag, signal, posting, materials, depths, baseline, fw) -> Diagnosis` (깊이·유형·이유·다음 행동을 채운 새 Diagnosis). RULES §3. `diagnose.py`의 `_profile`·`_score_line`을 재사용(공개 이름으로 꺼내거나 `diagnose.py`에 얇은 도우미 추가) |
| `engine/framework.py` | 새로 | `gap_v1.yaml` 로더, 버전 문자열 |
| `engine/diagnose.py` | 조금 | `_profile`, `_score_line`을 `gap.py`가 쓸 수 있게 공개(이름만). 판정 규칙은 바꾸지 않는다 |
| `pipeline.py` | 고침 | 진단 확정 지점(엔진 경로 393행 근처, AI 경로 511행 근처)에서 `depths` 계산 → `classify_gap` 적용 → `report.line_depths`, `framework_version`. 진행 표시(A46)는 새 단계 없이 "materials" 안에서 끝난다 |
| `verify.py` | 고침 | `_v5_diagnoses`에 V5-b(깊이 재계산 대조), V5-c(유형 일관성), V5-d(다음 행동 지어내기·인용 — V6 검사기 함수 재사용) |
| `brief.py` | 고침 | 점에 tier, "지금 할 일"을 RULES §1.3 순서로 고른 진단의 `next_action`으로(제안이 있으면 지금처럼 제안 우선 — 열린 질문으로 남김) |
| `report_md.py` | 고침 | 진단 절에 배지·GAP·다음 행동·깊이. 새 절 "요구사항 매칭표", 진단 절 끝에 한계 한 줄 |
| `ai/enrich.py` | 고침(P1) | `DiagnosisDraft.next_action: str = ""` 추가, 프롬프트에 유형을 **입력으로** 주고 문구만 다듬게. 검사 실패 시 템플릿 |
| `ai/prompts.py` | 고침(P1) | diagnose 프롬프트에 "유형·깊이는 바꾸지 말고 next_action 한 문장만" |
| `web/static/app.js` | 고침 | 배지, GAP 칩, 다음 행동(권장), 깊이 이름표+단서, 진단 절 아래 한계 한 줄. `innerHTML` 금지 규칙 지킴 |
| `web/static/index.html` | 고침 | 공통 요건 묶음 3개, "판정 기준" 안내 블록 |
| `web/static/style.css` | 고침 | 배지·칩 색. 기존 판정 태그와 겹치지 않는 모양(테두리형) |

## 5. 검증 (V5 확장, `verify.py`)

```text
for d in report.diagnoses:
    V5-a  기존
    V5-b  expected = max(depth(line) for line in d.line_ids)  # ctx.materials로 다시 계산
          d.depth != expected → Violation("V5", "진단:Sx", "깊이 불일치")
    V5-c  (d.verdict, d.depth, d.gap_type)가 RULES §3.2 표와 모순 → "GAP 유형 불일치"
    V5-d  next_action에 원문 밖 영문 기술명·숫자, 원문 밖 따옴표 인용 → "다음 행동 지어내기"
apply: 걸린 진단은 엔진 진단 + 엔진 처방으로 되돌림 (지금 V5 처리와 같은 자리)
```

- 엔진 결과는 정의상 V5-b·c에 걸리지 않아야 한다 → 테스트로 고정(엔진 출력 전체에 verify를 돌려 위반 0).

## 6. 화면

- **신호 카드**: 이름 옆 배지(필수/업무/우대). 소개·기타는 배지 없음.
- **한눈에 보기**: 점마다 배지. "지금 할 일"은 §4 brief 규칙.
- **내 자료 > 신호별 근거** (`renderMaterials`, app.js 1203행 근처)
  ```
  [신호 이름] [필수] [일부 있음]
  결론(note)
  [실행 GAP]  알고 있거나 써 봤지만, 직접 만든 결과로는 안 보여요.
  다음 행동 (권장)  ……
  근거 줄 3   "……"   [L2 교육 실습 · 단서: '부트캠프', '구현']
  ```
  - 정렬: RULES §1.3. 맨 위 요약 줄: "필수 신호 n개 중 증명 m개" + 기존 판정 태그 개수.
  - 진단 절 아래 작은 글씨: "판정은 적힌 글만 봅니다. 해 봤지만 적지 않은 경험은 알 수 없어요."
  - 기준 버전(`framework_version`)은 화면에 보이지 않는다. 결과 JSON과 개발 모드 사용량 표(`JDLENS_DEV_MODE`)에서만 확인한다.
- **공통 요건**: "필수 요건 / 주요 업무 / 우대 사항" 세 묶음, 각 안에서 보임·안 보임.
- 친구의 프론트 작업과 겹칠 수 있는 파일: `app.js`, `index.html`, `style.css`. 화면 단계 시작 전에 main을 받아 합치고, 화면 변경은 한 커밋(또는 작은 커밋 몇 개)에 모은다.

## 7. Markdown 내보내기

새 절 "요구사항 매칭표" (진단이 있을 때만):

| 요구사항 | 구분 | 내 경험 | 증빙 깊이 | GAP · 다음 행동 |
|---|---|---|---|---|
| S1 학습 작업 대기열 운영 | 필수 | 줄 4, 7 | L3 독립 구현 | 검증 GAP · 4번 줄의 결과물에 테스트 입력과 비교표를 … |

- "내 경험"은 줄 번호만(본문 인용은 아래 진단 절에 이미 있다).
- 끝줄: `판정은 적힌 글만 봅니다.` (기준 버전은 넣지 않는다)

## 8. 테스트 계획

| 파일 | 내용 |
|---|---|
| `tests/test_tier.py` | 섹션 조합별 tier, 정렬, AI 재묶음 후 재계산 |
| `tests/test_requirements.py` | 우대 공통 문장 포함, tier 값, 정렬 |
| `tests/test_depth.py` | `depth_lines.json` dev 절반 각 줄 기대값, 숫자 단서에서 연도·기간 제외, 나열 줄, 소제목 줄 None, 정규식 긴 입력 시간 상한 |
| `tests/test_gap.py` | `gap_cases.json` dev 절반, 판정표 각 칸 통과·실패, 다음 행동에 원문 밖 낱말 없음 |
| `tests/test_verify.py` | V5-b·c·d 통과·실패 케이스, 엔진 출력 위반 0 |
| `tests/test_pipeline.py` | 기본 모드 자료 있음 경로에 depth·gap_type·line_depths 채워짐, AI 판정 후 재계산 |
| `tests/test_enrich.py` | (P1) ReplayProvider로 next_action 통과·폴백 |
| `tests/test_report_md.py` | 매칭표, 판정 기준 줄 |
| `tests/test_web.py` | 응답 JSON 새 필드, 정적 파일에 `innerHTML` 없음(기존) |
| `tests/test_framework.py` | YAML 스키마, 버전 문자열 |
| `eval` | `python -m jdlens.eval depth` / `gap` 하위 명령: 라벨셋 test 절반 정확도 출력 (봉인 1회) |

## 9. DECISION.md에 남길 것

- **A54 필수/우대 구분 표시**: tier 규칙, 우대 공통 요건 포함, 정렬. 섹션 분리 측정 결과 숫자.
- **A55 증거 깊이**: 단서 사전, 줄 단위의 한계, 라벨셋 정확도.
- **A56 GAP 처방을 내장 판정 기준으로**: 판정표, 다음 행동 템플릿, 열린 질문 1~3의 결론, 출처 안내 없이 단서·한계 한 줄로 보이는 방식, 기준 버전은 내부 기록용.

## 10. 위험과 대응

| 위험 | 대응 |
|---|---|
| 섹션 분리가 틀리면 배지도 틀림 | 측정·기록. 배지 옆 문장 인용에 섹션 이름표가 이미 있어 사용자가 확인 가능 |
| 한 줄 판정이라 여러 줄 프로젝트 서술에서 깊이가 낮게 나옴 | 한계 문구 표시, 라벨셋에 그런 사례 포함해 크기 확인, 크면 블록 상속 후속 |
| 처방이 "커리어 조언"처럼 늘어남 | 문구는 YAML 템플릿 4개뿐, 공고 핵심어·줄 번호만 채움. 새 조언 추가는 DECISION 기록 필수 |
| 깊이가 점수처럼 읽힘 | 합계·평균 없음, 이름과 단서 함께 |
| 친구 프론트 작업과 충돌 | 화면 단계 직전 main 합치기, force-push 금지 |
