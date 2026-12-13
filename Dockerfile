# JD-Lens v2 — 웹 서비스 이미지 (PRD F10, C7)
# 빌드:  docker build -t jd-lens .
# 실행:  docker run --rm -p 8000:8000 --env-file .env jd-lens   (키가 없으면 기본 모드)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/src \
    PORT=8000

WORKDIR /app

# 의존성 먼저 (레이어 캐시). 개발용(requirements-dev.txt)은 넣지 않는다.
COPY requirements.txt ./
RUN pip install -r requirements.txt

# 실행 코드만. 테스트·골든 데이터는 .dockerignore로 뺀다.
COPY src/jdlens ./src/jdlens

# 코드는 root 소유·읽기 전용, 실행은 권한 없는 사용자.
RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin app \
    && chmod -R a+rX /app
USER app

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import os,sys,urllib.request; r=urllib.request.urlopen('http://127.0.0.1:%s/healthz' % os.environ.get('PORT','8000'), timeout=4); sys.exit(0 if r.status==200 else 1)"

# 셸 형식으로 ${PORT}를 펼친다. exec로 uvicorn이 PID 1이 되어 종료 신호를 바로 받는다.
# --proxy-headers: 앞단 프록시의 X-Forwarded-* 반영 (FORWARDED_ALLOW_IPS로 믿을 프록시 지정).
CMD exec uvicorn jdlens.web.app:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers --no-server-header
