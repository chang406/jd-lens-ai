# CLAUDE.md — AI 개발 지침 (JD-Lens)

이 저장소에서 일하는 AI 에이전트(Claude Code와 그 서브에이전트)와 사람이 지킬 규칙이다.
요구사항은 `PRD.md`, 결정은 `DECISION.md`, 개발 파이프라인(역할·권한·비용)은 `docs/PIPELINE.md`가 기준이다.

## 1. 작업 시작 전
1. `PRD.md`의 기능 번호(F1~F12), 검증 규칙(V1~V7), 완료 기준(C1~C9)을 확인한다.
2. 모호하면 추측하지 말고 `DECISION.md`에 A번호로 "모호한 점 / 결정 / 근거"를 적고 진행한다. 기능 단위로 적고, 사소한 수정마다 적지 않는다.
3. `src/jdlens/models.py`는 모듈 사이의 계약이다. 바꾸면 DECISION.md에 남긴다.

## 2. 핵심 원칙
- **근거는 포인터**: 공고·내 자료를 가리키는 근거는 문장 ID(`duties-3`)와 줄 번호로만 다룬다. 인용 글자는 `Posting.text_of()` / `Materials.text_of()`로 코드가 꺼낸다. LLM 출력 스키마에 공고·내 자료 인용 필드를 만들지 않는다 (A2).
- **엔진 먼저, AI는 보강**: 모든 기능은 LLM 없이 동작하는 엔진 결과가 먼저 있다. AI 결과는 검증을 통과할 때만 엔진 결과를 바꾸고, 실패·예산 초과면 엔진 결과로 돌아간다. AI 단계는 예외를 밖으로 던지지 않는다 (A3).
- **판단과 확인의 분리**: 문장 묶기·이름·설명은 LLM이 할 수 있다. 공통/고유 판정 규칙, 점수, 검증은 코드가 한다.
- **사실과 가설 분리**: `Fact`(이번 실행에서, 또는 같은 날 먼저 열어 둔 기사로 확인 — A48)와 `Hypothesis`(항상 "가설" 표시)를 섞지 않는다.
- 점수·합격 확률을 사용자에게 보이지 않는다. 진단은 커버리지로만 요약한다.

## 3. 구조
```
src/jdlens/
├── models.py      계약          ├── verify.py    V1~V7, apply
├── intake/        공고 입력     ├── pipeline.py  analyze / chat / reverify
├── engine/        결정적 엔진   ├── report_md.py Markdown
├── ai/            LLM 층        ├── eval/        골든 평가
├── web/           FastAPI·화면  └── data/baselines/*.yaml
```
- `intake/`, `engine/`, `verify.py`는 LLM과 네트워크를 쓰지 않는 순수 함수다 (`intake/fetch.py`만 네트워크).
- 같은 입력이면 같은 출력이다. 엔진에서 현재 시각·난수·집합 순서에 기대지 않는다.

## 4. 테스트 규칙 (하네스)
- `pytest`는 **API 키 없이, 외부 네트워크 없이** 돈다. `src/tests/conftest.py`가 키를 지우고 외부 소켓 연결을 막는다. 이 장치를 끄거나 우회하지 않는다.
- LLM이 필요한 경로는 `ReplayProvider` 고정 응답(`src/tests/fixtures/replay/`)으로 테스트한다.
- 실제 API 테스트는 `@pytest.mark.e2e`로만 쓰고 기본 실행에서 빠진다. **비용이 드는 실행은 사용자 승인 후에만** 한다.
- 새 규칙·도구에는 통과·실패 테스트를 함께 쓴다. `pytest`가 통과하기 전에는 "완료"라고 말하지 않는다.
- 실패한 테스트만 다시 돌리며 고치고, 전체는 마지막에 돌린다.

## 5. 평가 규칙
- 골든 공고 원문과 라벨은 자료 폴더의 `golden/`에 둔다(§6). 테스트·코드에 골든 문장을 복사하지 않는다.
- 분류기 튜닝은 **dev(딥파인·다키클라우드)만** 보고 한다. test(업스테이지·네이버클라우드)를 본 뒤의 수정은 DECISION.md에 "열람 후"로 따로 적는다 (A5~A7).
- 규칙은 일반화되어야 한다. 특정 공고의 회사명·문구에 맞춘 규칙을 넣지 않는다.

## 6. 데이터·보안 규칙
- **이 저장소는 공개다.** 코드·문서·지어낸 예시만 둔다. 실제 공고 원문, 라벨, 실측 원자료, 개인 기록은 저장소 밖 자료 폴더(`../jd-lens-data`, `JDLENS_DATA_DIR`)에 둔다 (A52). 이 저장소 안에 자료 폴더를 만들거나 링크를 걸지 않는다.
- 자료 폴더는 없을 수 있다. 위치는 `eval/data_dir.py`로만 찾고, 없으면 그 테스트만 건너뛴다.
- 올리기 전에 자료 폴더가 있는 컴퓨터에서 `pytest`를 돌린다(`test_repo_hygiene.py`). 커밋 이름과 문서에 개인 정보나 비공개 자료의 이름을 쓰지 않는다.
- `.env`, API 키, 실제 이력서는 커밋하지 않는다. 내 자료는 메모리에서만 다루고 로그에 남기지 않는다.
- 사용자가 준 URL 1건과 동향용 페이지만 연다. 모든 URL은 `intake.fetch.fetch_url`(SSRF 차단, 검증한 IP로 연결 고정, robots, 크기·시간 제한)을 거친다.
- 정규식은 길이 제한을 둔다(역추적 DoS). 입력 크기·문장 수 상한을 지킨다.
- 화면 JS는 `innerHTML`을 쓰지 않는다(테스트가 막는다). 링크는 `http(s)`만.

## 7. 화면 문구
- 한국어, 쉬운 존댓말. "정보 / 공통 / 이 공고만의 신호 / 내 자료에 있음·일부만 있음·내 자료에 없음 / 지원 전에 확인하세요(걸림 조건) / 가설".
- "회사 공식 입장이 아니며, 기준일 기준의 공개 자료 분석입니다" 안내를 둔다.

## 8. 서브에이전트에게 일을 맡길 때
- 브리핑에 **수정해도 되는 파일 목록**과 금지 사항(커밋, 키, 네트워크, 골든 열람 범위)을 적는다.
- 커밋은 총괄만 한다. 결과는 `git status`로 배정 밖 파일이 바뀌지 않았는지 확인한다.
- 리뷰 에이전트는 읽기 전용이고, 지적에는 증거(실행한 것과 본 것)를 붙이게 한다.

## 9. 커밋·PR 규칙
커밋 이름과 PR 설명은 **짧은 영어**로 쓴다.

- 커밋 형식: `<type>(<scope>): <imperative verb> <target>` (50자 이내). 예: `feat(auth): add social login token refresh`, `fix(api): prevent null error on user fetch`
- 동사는 명령형만 쓴다: `Add`, `Fix`, `Update`, `Remove`, `Refactor`.
- 쓰지 않는 낱말: `enhance`, `improve`, `optimize`, `implement`, `ensure`, `handle`, `logic`, `functionality`.
- 본문은 쓰지 않는다. 호환이 깨지는 변경일 때만 쓴다.
- `Co-authored-by`, "Generated with" 같은 도구 표시 줄, 요청자·출처 표시를 붙이지 않는다. 작성자는 사람(저장소 주인)으로 둔다.
- PR 제목은 커밋 형식과 같다. 본문은 아래 세 절만, 절마다 항목 3개 이하, 짧은 명사·동사구로 쓴다.
  ```
  ## Changes
  - (항목당 10단어 이내)
  ## Scope
  - (바꾼 파일·모듈)
  ## Test
  - (확인한 테스트)
  ```
- 커밋 이름과 문서에 개인 정보나 비공개 자료의 이름을 쓰지 않는다. 자세한 이유는 `DECISION.md`에 적는다.
- 이미 올린 커밋의 이름은 바꾸지 않는다. 함께 쓰는 저장소라 기록을 다시 쓰면 다른 사람의 작업이 어긋난다.

## 10. 자주 쓰는 명령
```bash
pip install -r requirements-dev.txt
make run                     # 로컬 서버 (127.0.0.1:8000)
make test                    # pytest (키·네트워크 없이)
make eval                    # 골든 평가
make eval-compare            # 초기 프로토타입(v1-archive)과 비교
pytest -m e2e                # 실제 API — 사용자 승인 후
docker build -t jd-lens . && docker run --rm -p 8000:8000 jd-lens
```
