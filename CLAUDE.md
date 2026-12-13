# CLAUDE.md — AI 개발 지침

이 저장소에서 일하는 AI 에이전트(Claude Code 등)와 사람이 지켜야 할 규칙이다.
**스펙은 저장소에 있다**: 요구사항은 `PRD.md`, 결정은 `DECISION.md`가 기준이다.

## 1. 작업 시작 전
1. `PRD.md`에서 이번 작업에 해당하는 기능 번호(F1~F9)와 검증 항목(V1~V7)을 먼저 읽는다.
2. 요구사항이 모호하면 추측해서 구현하지 않는다. `DECISION.md`에 D번호로 "모호한 점 / 결정 / 근거"를 적고 진행한다.
3. PRD 범위 밖(§9 로드맵) 기능은 만들지 않는다.

## 2. 프로젝트 구조
```
src/
├── app.py                  # Streamlit 화면 (F8)
├── jdlens/
│   ├── models.py           # Pydantic 모델: Signal, Fact, Diagnosis, Rewrite, Proposal, Report
│   ├── agent.py            # Tool Use 루프 (단계 A/B)
│   ├── prompts.py          # 단계별 시스템 프롬프트
│   ├── report.py           # 리포트 → Markdown
│   ├── tools/
│   │   ├── posting.py      # fetch_job_posting, 섹션 분리 (F1)
│   │   ├── baseline.py     # compare_with_baseline, score_signals (F2)
│   │   ├── web.py          # fetch_page (F3)
│   │   ├── materials.py    # load_my_materials, 연락처 가림 (F4)
│   │   └── verify.py       # verify_report, V1~V7 (F7)
│   └── data/baselines/ai_infra.yaml
└── tests/
    ├── fixtures/           # 공고·페이지·이력서·LLM 응답 고정본
    ├── test_posting.py
    ├── test_baseline.py
    ├── test_materials.py
    └── test_verify.py
```

## 3. 코드 규칙
- **도구는 순수 함수**: `tools/` 안의 함수는 LLM을 부르지 않는다. 같은 입력이면 같은 출력이다.
- **스키마 우선**: 도구 입출력과 리포트는 `models.py`의 Pydantic 모델로 정의한다. 도구 JSON Schema는 모델에서 생성한다.
- **도구 에러**: 예외를 밖으로 던지지 않고 `{"error": "사유"}`를 돌려준다. 루프는 이를 `tool_result`(is_error=True)로 전달한다.
- **판단과 확인의 분리**: 신호 묶기·검색어·진단 판정은 LLM이 한다. 점수 계산과 모든 검증은 코드가 한다.
- **사실 vs 가설**: 확인된 사실(`Fact`)과 추론(`Hypothesis`)을 다른 모델로 둔다. 섞지 않는다.
- **저장 조건**: `verify_report`를 통과하지 않은 결과는 화면에 "확인됨"으로 보여주지 않는다.
- 타입 힌트를 쓴다. 함수는 짧게 유지한다.

## 4. 테스트 규칙 (Harness)
- 새 도구나 검증 규칙을 만들면 **테스트를 먼저 또는 함께** 작성한다.
- 검증 규칙 V1~V7마다 통과 사례와 실패 사례 테스트가 최소 1개씩 있어야 한다.
- 테스트는 API 키 없이 `tests/fixtures/`의 고정본으로 돌아가야 한다. 실제 API 호출 테스트는 `@pytest.mark.e2e`로 분리한다.
- **`pytest`가 통과하기 전에는 작업을 "완료"라고 말하지 않는다.**
- 골든 테스트 기대값(업스테이지 공고: 자동화 루프 = 강함, Python = 공통)은 근거 없이 바꾸지 않는다. 바꿔야 하면 DECISION.md에 기록한다.

## 5. 프롬프트 규칙 (`prompts.py`)
- 인용은 원문에서 **글자 그대로 복사**하라고 명시한다. 인용은 원문 언어 그대로 쓴다.
- 이력서 고쳐 쓰기에서 원문에 없는 사실은 `[채워 넣기: …]`로만 쓰라고 명시한다.
- 출력은 정해진 JSON 스키마로만 받는다.
- 단계 B에는 검증을 통과한 단계 A 결과만 넣는다 (PRD §7.4).

## 6. 데이터·보안 규칙
- `.env`, API 키, 실제 이력서 텍스트는 커밋하지 않는다 (`.gitignore` 확인).
- 공고·기사 원문 전체를 저장소에 커밋하지 않는다. fixture는 테스트에 필요한 발췌만 둔다.
- 이력서는 파일로 저장하지 않는다. 로그에 이력서 내용을 남기지 않는다.
- 사용자가 준 URL 외에 다른 페이지를 대량으로 수집하는 코드를 쓰지 않는다.

## 7. 화면 문구 규칙
- 한국어, 쉬운 존댓말. 전문 용어 대신 "공통 / 이 공고만의 신호 / 증명됨·일부·없음 / 가설".
- 점수나 합격 확률을 보여주지 않는다. 진단 요약은 커버리지로만.
- 결과 화면에 "회사 공식 입장이 아니며, 기준일 기준"이라는 안내를 둔다.

## 8. 자주 쓰는 명령
```bash
pip install -r requirements.txt
streamlit run src/app.py
pytest -q                 # API 없이 전체 테스트
pytest -q -m e2e          # 실제 API 호출 (ANTHROPIC_API_KEY 필요)
```
