# JD-Lens

> 채용공고 하나를 **문장 단위 근거 지도**로 바꿔, 이 공고만의 신호를 찾고 내 자료를 진단하고 포트폴리오를 제안하는 서비스

같은 직무의 공고는 필수 요건이 거의 같아서, 취준생은 어디에나 낼 수 있는 비슷한 포트폴리오를 만들게 됩니다.
JD-Lens는 공고의 모든 문장을 **정보 / 공통 / 고유**로 나누고 이유를 붙여, 흔한 문장은 접고 **이 공고만의 신호**를 앞에 보여줍니다.

JD-Lens는 자율 개발 파이프라인(총괄 에이전트 + 역할별 서브에이전트)으로 설계·구현했습니다 (`docs/PIPELINE.md`).

## 평가 성적표 (2026-12-14)

골든 공고 4건(152문장)으로 쟀습니다. 정답은 서로 독립적으로 돌린 AI 라벨러 2개가 붙였고, 둘이 고유 여부로 엇갈린 7문장은 뺐습니다. 다시 만들기: `PYTHONPATH=src python -m jdlens.eval.scorecard [--ai]` → `reports/scorecard.md` (골든 원문이 든 [자료 폴더](#저장소와-자료-폴더)가 있어야 합니다)

| 지표 | 기본 모드 (LLM 없음) | AI 모드 (claude-sonnet-5-5) |
|---|---|---|
| 문장 분류 macro F1 (고유·공통), 전체 / **test** | 0.889 / **처음 잰 값 0.82**, 규칙을 고친 뒤 0.839 | 같음 (분류는 두 모드 모두 같은 코드) |
| 고유 문장 재현 / 정밀, 전체 | 0.853 / 0.829 | 같음 |
| 골든 고유 문장이 신호에 들어간 비율 | 0.647 | 0.667 ~ 0.706 |
| 신호에 넣은 문장 중 실제 고유 비율 | 0.957 | 0.907 ~ 0.959 |
| 근거 문장 ID 중 공고에 없는 것 | **0 / 87** | **0 / 279** |
| 화면에 나간 따옴표 인용 중 원문에 없는 것 | **0 / 66** | **0 / 39** (검사 확장 뒤), 확장 전 2 / 84 |
| 공고 1건 비용 | $0 | 평균 $0.020~0.021, 최대 $0.039 |
| 공고 1건 시간 (중앙값) | 13ms | 13~14초 |
| 같은 입력 3번 → 결과 완전 동일 | 4/4 공고 | 1/4 (신호 묶음 Jaccard 0.83~0.93) |
| AI 라벨러 2개 사이의 일치도 (참고) | Cohen's κ 0.915 (3분류), 0.876 (고유 대 나머지), 일치 94.7% | |

- **처음 보는 공고의 성능은 test 0.82**입니다. 봉인한 공고로 한 번만 잰 값입니다. 0.839는 그 결과를 본 뒤 규칙을 고쳐 다시 잰 값이고(A7), 나머지 칸도 고친 규칙으로 쟀습니다. dev(0.972)는 규칙 튜닝에 쓴 공고라 높게 나옵니다.
- AI 모드는 공고마다 3회씩 세 번(총 36회) 돌렸고, 비용은 앱의 가격표로 환산한 값입니다. 범위로 적은 칸은 세 번의 값입니다.
- **한계**: 공고 4건·고유 문장 34개뿐이라 통계가 아니라 점검용 숫자입니다 (고유 문장 1개가 재현율 약 3%p). 직무는 AI 인프라/MLOps 하나이고, 내 자료 진단·회사 동향은 이번 측정에 넣지 않았습니다. 처음 두 번(24회) 중 2회에서 원문에 없는 따옴표 인용이 1개씩 남아, 따옴표 검사를 제안의 산출물·완료 기준 칸까지 넓혔습니다(A33). 넓힌 뒤 12회에서는 0건이지만, 원래도 드물게 나오던 문제라 이 12회만으로 고쳐졌다고 증명되지는 않습니다(검사 동작은 단위 테스트로 확인). 자세한 내용은 `DECISION.md` A32·A33.

## 무엇이 다른가
- **근거는 포인터**: 신호·진단·대화의 근거는 문장 ID와 줄 번호로만 가리키고, 화면의 인용 글자는 코드가 원문에서 꺼냅니다. 지어낸 인용이 나올 수 없습니다.
- **API 키 없이도 끝까지 동작**: 기본 모드는 LLM 없이 결정적으로 모든 결과를 냅니다. 키를 넣으면 AI 모드가 신호 이름·진단 설명·제안·대화·회사 동향을 보강하고, 실패하거나 비용 상한에 닿으면 기본 결과로 돌아갑니다.
- **공고와 대화하기**: 질문하면 근거 문장이 달린 답을 줍니다. 공고에 없는 내용은 없다고 답합니다.
- **공정한 평가**: 골든 공고를 dev/test로 나눠 test를 봉인한 채 평가했습니다 (맨 위 성적표).

## 주요 기능
| 기능 | 기본 모드 | AI 모드 |
|---|---|---|
| 공고 입력 (공고 페이지 전체 붙여넣기 → 메뉴·추천 공고 걸러 내기), 섹션·문장 분리 | ✓ | ✓ |
| 한눈에 보기 대시보드(흔한 요건 대 이 공고만의 신호), 근거 문장 모아 보기, PDF 한 장 | ✓ | ✓ |
| 이 공고만의 신호 (강함/보통, 강도는 코드 규칙) | ✓ 묶기·이름 결정적 | ✓ LLM이 묶기·이름 보강 |
| 지원 걸림 조건 경고 (경력 연차·학력·필수 자격) | ✓ | ✓ |
| 내 자료 진단: 신호별 내 자료에 있음/일부만 있음/내 자료에 없음 + 공통 요건 중 보이는 것 | ✓ | ✓ 설명 보강 |
| 내 자료의 포트폴리오 링크 읽기(최대 3개) + 읽음/읽지 못함 표시 | ✓ | ✓ |
| 포트폴리오 제안 2개 (최소 버전·확장 두 단계 완료 기준) | ✓ | ✓ |
| 이미지로 된 PDF(스캔·화면 캡처) 읽기 | — 다른 방법 안내 | ✓ AI가 글자를 옮겨 적음 |
| 공고와 대화하기 | ✓ 근거 문장 검색 | ✓ 근거 기반 답 |
| 회사 최근 동향 (최근 6개월, URL·날짜·페이지 인용 검증) | — | ✓ |
| 회사 알아보기 (공식 사이트·테크 블로그를 찾아 읽고 출처와 함께 요약) | — | ✓ |
| 이력서 고쳐 쓰기 (없는 사실은 `[채워 넣기]`) | — | ✓ |
| 검증 하네스 V1~V7, Markdown/JSON 내려받기 | ✓ | ✓ |

## 기술 스택
| 영역 | 사용 |
|---|---|
| 언어 | Python 3.11+ |
| 서버 | FastAPI, Uvicorn |
| 화면 | HTML + CSS + 바닐라 JS (빌드 단계 없음) |
| 스키마 | Pydantic v2 |
| LLM (선택) | Claude API — 구조화 출력, 웹 검색 도구 |
| 수집 | httpx (SSRF 차단·IP 고정), BeautifulSoup, pypdf |
| 테스트 | pytest (키 없음·외부 네트워크 차단 하네스) |
| 배포 | Docker (비루트, 헬스체크) |

## 설치와 실행

### 로컬
```bash
python -m venv .venv
source .venv/bin/activate              # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt

cp .env.example .env                   # 키를 비워 두면 기본 모드
make run                               # = PYTHONPATH=src uvicorn jdlens.web.app:app --port 8000
```
브라우저에서 `http://127.0.0.1:8000`을 엽니다.

### Docker
```bash
docker build -t jd-lens .
docker run --rm -p 8000:8000 --env-file .env jd-lens
# 또는
docker compose up
```
`GET /healthz`가 `{"status":"ok","mode":"basic"|"ai"}`를 돌려줍니다.

웹에 올릴 때 필요한 설정과 주의할 점은 `docs/DEPLOY.md`에 있습니다.

### 환경 변수
| 이름 | 기본값 | 뜻 |
|---|---|---|
| `ANTHROPIC_API_KEY` | (없음) | 있으면 AI 모드 |
| `JDLENS_USE_CLI_PROFILE` | `false` | `true`면 키 대신 `ant auth login` 프로필로 AI 모드 |
| `JDLENS_MODEL` | `claude-sonnet-5-5` | AI 모드 모델 |
| `JDLENS_MAX_COST_USD` | `0.50` | 분석 1회 비용 상한 |
| `JDLENS_DAILY_MAX_COST_USD` | `5.0` | 서버 전체 하루 비용 상한 |
| `JDLENS_RATE_LIMIT_PER_MIN` | `20` | IP당 분당 요청 수 |
| `JDLENS_ALLOW_FETCH` | `true` | URL 가져오기 허용 |
| `JDLENS_TRIM_MODEL` | `claude-haiku-5-5` | 붙여넣은 페이지에서 공고 본문 줄 범위를 고르는 가벼운 모델 (AI 모드) |
| `JDLENS_OCR_MODEL` | `claude-haiku-5-5` | 이미지로 된 PDF의 글자를 읽는 모델 (AI 모드) |
| `JDLENS_NEWS_MODEL` | `claude-haiku-5-5` | 회사 동향과 회사 알아보기에서 기사·사이트·글을 찾고 고르는 모델. 요약은 `JDLENS_MODEL` (AI 모드) |
| `JDLENS_MAX_INPUT_CHARS` | `50000` | 공고·자료 글자 수 상한 |
| `JDLENS_TRUST_PROXY` | `false` | 앞단 프록시의 X-Forwarded-For 신뢰 |
| `JDLENS_ACCESS_PASSWORD` | (없음) | 설정하면 `/healthz`를 뺀 모든 경로에 접속 비밀번호(HTTP Basic)를 건다. 지인에게 임시 주소로 공유할 때 사용 |
| `JDLENS_ACCESS_USER` | `jdlens` | 접속 비밀번호의 아이디 |
| `JDLENS_DATA_DIR` | `../jd-lens-data` | 평가·테스트용 자료 폴더. 앱은 쓰지 않음 |
| `JDLENS_TRENDS_FOCUS` | `true` | 회사 동향 요약에 기사의 관련 문단만 보낸다. `false`면 앞에서부터 잘라 보낸다 (비교 실행용, A58). 단계마다 숫자만 담은 `jdlens.trace` 로그 줄이 남는다 |
| `JDLENS_DEV_MODE` | `false` | `true`면 화면에 AI/기본 모드 표시, 사용량(토큰·비용) 표, AI 단계 실패 이유를 보인다 (개발자용) |

## 사용 방법
1. 공고를 편한 방법으로 넣습니다: 링크 붙여넣기, 공고 페이지에서 Ctrl+A(⌘A)로 복사한 글 붙여넣기, PDF·Word(.docx)·txt·md 파일 끌어다 놓기(A41). 링크나 파일을 못 읽으면 분석 전에 다른 방법을 안내합니다. 메뉴·추천 공고·푸터는 걸러 내고(A34), 추천 문구 앞 이름과 연락처는 가립니다(A35).
2. (선택) 이력서·포폴도 글, 링크(3개까지), 파일(5개, 합계 20MB까지)을 섞어서 넣을 수 있습니다. 전화번호·이메일은 가려지고, 서버에 저장되지 않습니다.
3. **분석하기** → 맨 위 "한눈에 보기"에서 핵심과 지금 할 일을 보고, 궁금한 카드만 펼칩니다. 카드마다 맨 위 한 문장이 읽는 법을 알려 줍니다.
4. 포트폴리오 제안은 2개이고, 각각 "최소 버전"과 "확장" 완료 기준이 있습니다. 기간은 직접 정하세요.
5. **공고와 대화하기**에서 질문하고, 결과를 Markdown·JSON으로 내려받습니다.

## API
| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/healthz` | 상태와 모드 |
| POST | `/api/analyze` | `{text(글 또는 링크) \| url, materials?, want_proposals, want_trends, company?}` → 리포트 JSON |
| POST | `/api/analyze/upload` | multipart (`posting_file` \| `text` \| `url`, 자료 `files` 최대 5개, 합계 20MB) → 리포트 JSON |
| | 위 두 주소에 `Accept: application/x-ndjson` | 진행 단계와 중간 결과를 한 줄에 하나씩 보낸다 (A46) |
| POST | `/api/chat` | `{posting, question}` → 근거 문장 ID가 달린 답 |
| POST | `/api/report.md` | `{report}` → 다시 검증한 뒤 Markdown 파일 |

## 테스트와 평가
```bash
make test                               # pytest: API 키 없이, 외부 네트워크 차단 상태로 751개
pytest -m e2e                           # 실제 API (키 필요, 비용 발생 — 사용자 승인 후)
PYTHONPATH=src python -m jdlens.eval --split test
make eval-compare                       # 초기 프로토타입(git 태그 v1-archive)과 같은 채점기로 비교
```

### 저장소와 자료 폴더
이 저장소에는 코드와 문서만 둡니다. 실제 공고 원문, 라벨, 실측 원자료처럼 공개하지 않는 것은 저장소 **밖의** 자료 폴더에 둡니다.
```
작업 폴더/
├── jd-lens-ai/        # 이 저장소 (공개)
└── jd-lens-data/      # 자료 폴더 (비공개, 없어도 됨)
```
- 나란히 두면 알아서 찾고, 다른 곳에 두면 `JDLENS_DATA_DIR`로 알려 줍니다.
- **자료 폴더가 없어도 앱과 테스트는 그대로 돕니다.** 골든 원문이 필요한 테스트만 건너뜁니다.
- `test_repo_hygiene.py`가 키·문서 파일·실제 공고 문장이 커밋할 파일에 섞이지 않았는지 검사합니다.

### 골든 평가 결과

| 골든 평가 | 고유 재현 | 공통 재현 | macro F1 |
|---|---|---|---|
| test 봉인 1회 (처음 본 공고) | 0.76 | 0.84 | 0.82 |
| 신호 묶기 수정 뒤 test (열람 후) | 0.81 | 0.84 | 0.84 |
| dev (튜닝에 씀) | 0.92 | 1.00 | 0.97 |
| 초기 프로토타입, dev / test (둘 다 튜닝에 씀) | 0.62 / 0.95 | 0.90 / 0.98 | 0.77 / 0.96 |

자세한 해석은 `DECISION.md` A6·A7.

## 프로젝트 구조
```
jd-lens-ai/
├── PRD.md · DECISION.md · README.md · CLAUDE.md
├── docs/PIPELINE.md          # 자율 개발 파이프라인 설계와 실행 기록
├── docs/DEPLOY.md            # 웹 배포 준비 사항
├── Dockerfile · docker-compose.yml · Makefile · requirements*.txt
└── src/
    ├── jdlens/
    │   ├── models.py         # 데이터 계약 (근거 = ID 포인터)
    │   ├── intake/           # capture.py 페이지 복붙 정제, posting.py 섹션·문장 분리, fetch.py 안전한 URL 가져오기
    │   ├── engine/           # baseline, classify, signals, materials, diagnose, propose, chat
    │   ├── ai/               # provider(Null/Replay/Anthropic, 비용 상한), enrich(검증·폴백), prompts
    │   ├── verify.py         # V1~V7
    │   ├── pipeline.py       # analyze / chat / reverify
    │   ├── report_md.py      # Markdown 리포트
    │   ├── eval/             # 골든 평가 (python -m jdlens.eval)
    │   ├── web/              # FastAPI 앱, 속도 제한, static/ 화면
    │   └── data/baselines/ai_infra.yaml
    └── tests/                # 704개 + e2e 16개(실제 API, 기본 실행에서 빠짐)
```

## 한계
- 직무 기준선은 AI 인프라 / MLOps 1종입니다.
- 골든 공고는 4건(고유 문장 34개)이라 평가 숫자는 점검용이지 통계가 아닙니다.
- 근거는 문장 단위라, 긴 문장의 일부만 인용할 수 없습니다.
- 회사 동향과 가설은 공개 자료 기반 참고 정보이며 회사의 공식 입장이 아닙니다.
- 공고 본문은 첫 섹션 제목(주요 업무·자격 요건 등)을 기준으로 찾습니다. 제목이 전혀 없는 글은 걸러 내지 않고 전체를 씁니다.
- AI 모드는 실제 API로 골든 공고 4건을 24회 돌려 봤습니다 (위 성적표). 회사 동향은 실제 API로 회사 3곳을 돌려 비용과 결과를 확인했습니다(1회 약 $0.03~0.05, `DECISION.md` A48). 회사 알아보기도 회사 3곳을 돌려 확인했습니다(1회 약 $0.05~0.08, A51). 내 자료 진단의 AI 단계는 고정 응답으로만 검증했습니다.

## 라이선스
코드와 문서는 [MIT](LICENSE)입니다. 함께 든 Pretendard 글꼴은 [SIL OFL 1.1](src/jdlens/web/static/fonts/LICENSE-Pretendard.txt)을 따르고, 문서에 짧게 인용한 채용공고 표현의 권리는 각 회사에 있습니다.
