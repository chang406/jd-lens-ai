# 진단을 GAP 처방으로 — 작업 문서 묶음

2026-12-17 결정("진단을 GAP 처방으로", 기반 작업으로 필수/우대 구분 먼저)을 구현하기 위한 문서다.

| 문서 | 내용 |
|---|---|
| [PRD.md](PRD.md) | 무엇을, 왜: F13 필수/우대, F14 증거 깊이, F15 GAP 처방, F16 내장 판정 기준(단서·버전 표시), 수용 기준, 열린 질문 |
| [RULES.md](RULES.md) | 판정 규칙 초안: tier, L1~L5 단서와 판정, GAP 판정표, 다음 행동 템플릿, 라벨셋 |
| [SDD.md](SDD.md) | 어떻게: 데이터 계약, 모듈, 파이프라인, V5 확장, 화면, Markdown, 테스트 |
| [TASKS.md](TASKS.md) | 단계·브랜치·작업 순서, 커밋 이름 예, 기록·측정 여부 |

## 맥에서 시작하기

1. `TASKS.md` §0대로 main을 받고 `feat/required-preferred` 브랜치를 판다.
2. 이 폴더를 `docs/specs/gap-prescription/`에 복사한다 (공개해도 되는 내용만 있다).
3. Claude Code에게: "docs/specs/gap-prescription/TASKS.md 1단계를 진행해줘. PRD·SDD·RULES를 기준으로."
4. 3단계 전에 PRD §8 열린 질문 세 개에 답한다.

## 기준이 된 코드

공개 저장소 main `9d14adb` (2026-12-17).
