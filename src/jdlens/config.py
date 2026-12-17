"""환경 변수 설정 (PRD §8, F11).

| 변수 | 기본값 |
|---|---|
| ANTHROPIC_API_KEY | 없음 → 기본 모드 (LLM 0회) |
| JDLENS_MODEL | claude-sonnet-5-5 |
| JDLENS_TRIM_MODEL | claude-haiku-5-5 (붙여넣은 페이지에서 공고 본문 고르기, A34) |
| JDLENS_OCR_MODEL | claude-haiku-5-5 (이미지로 된 PDF 읽기, A44) |
| JDLENS_NEWS_MODEL | claude-haiku-5-5 (회사 동향·회사 알아보기: 검색과 고르기, A48·A51) |
| JDLENS_MAX_COST_USD | 0.50 (실행당 상한) |
| JDLENS_DAILY_MAX_COST_USD | 5.0 (프로세스 전체 하루 상한, UTC 자정 초기화) |
| JDLENS_RATE_LIMIT_PER_MIN | 20 (IP당 분당 요청) |
| JDLENS_ALLOW_FETCH | true (URL 가져오기·동향과 회사 페이지 열기 허용) |
| JDLENS_MAX_INPUT_CHARS | 50000 |
| JDLENS_TRENDS_FOCUS | true (동향 요약에 기사의 관련 문단만 보낸다, A58) |
"""
from __future__ import annotations

import os
from collections.abc import Mapping

from pydantic import BaseModel, Field

_TRUE = {"1", "true", "yes", "on", "y"}
_FALSE = {"0", "false", "no", "off", "n", ""}


def _parse_bool(raw: str) -> bool:
    v = raw.strip().lower()
    if v in _TRUE:
        return True
    if v in _FALSE:
        return False
    raise ValueError(f"불리언 값이 아님: {raw!r}")


class Settings(BaseModel):
    anthropic_api_key: str | None = Field(default=None, repr=False)
    model: str = "claude-sonnet-5-5"
    trim_model: str = "claude-haiku-5-5"
    ocr_model: str = "claude-haiku-5-5"
    news_model: str = "claude-haiku-5-5"
    max_cost_usd: float = Field(default=0.50, ge=0)
    daily_max_cost_usd: float = Field(default=5.0, ge=0)
    rate_limit_per_min: int = Field(default=20, ge=1)
    allow_fetch: bool = True
    max_input_chars: int = Field(default=50_000, ge=1)
    use_cli_profile: bool = Field(
        default=False,
        description="키 대신 `ant auth login` 프로필로 AI 모드를 켠다 (JDLENS_USE_CLI_PROFILE=true, A15)",
    )

    trends_focus: bool = Field(
        default=True, description="동향 요약에 기사의 관련 문단만 보낸다 (JDLENS_TRENDS_FOCUS=false로 끄고 비교, A58)"
    )
    dev_mode: bool = Field(
        default=False, description="개발자 화면(사용량·비용)을 보인다 (JDLENS_DEV_MODE=true, A18)"
    )

    @property
    def ai_enabled(self) -> bool:
        return bool(self.anthropic_api_key) or self.use_cli_profile

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        env = os.environ if env is None else env
        data: dict[str, object] = {}
        key = env.get("ANTHROPIC_API_KEY", "").strip()
        if key:
            data["anthropic_api_key"] = key
        if env.get("JDLENS_MODEL", "").strip():
            data["model"] = env["JDLENS_MODEL"].strip()
        if env.get("JDLENS_TRIM_MODEL", "").strip():
            data["trim_model"] = env["JDLENS_TRIM_MODEL"].strip()
        if env.get("JDLENS_OCR_MODEL", "").strip():
            data["ocr_model"] = env["JDLENS_OCR_MODEL"].strip()
        if env.get("JDLENS_NEWS_MODEL", "").strip():
            data["news_model"] = env["JDLENS_NEWS_MODEL"].strip()
        if env.get("JDLENS_MAX_COST_USD", "").strip():
            data["max_cost_usd"] = float(env["JDLENS_MAX_COST_USD"])
        if env.get("JDLENS_DAILY_MAX_COST_USD", "").strip():
            data["daily_max_cost_usd"] = float(env["JDLENS_DAILY_MAX_COST_USD"])
        if env.get("JDLENS_RATE_LIMIT_PER_MIN", "").strip():
            data["rate_limit_per_min"] = int(env["JDLENS_RATE_LIMIT_PER_MIN"])
        if "JDLENS_ALLOW_FETCH" in env:
            data["allow_fetch"] = _parse_bool(env["JDLENS_ALLOW_FETCH"])
        if "JDLENS_USE_CLI_PROFILE" in env:
            data["use_cli_profile"] = _parse_bool(env["JDLENS_USE_CLI_PROFILE"])
        if "JDLENS_TRENDS_FOCUS" in env:
            data["trends_focus"] = _parse_bool(env["JDLENS_TRENDS_FOCUS"])
        if "JDLENS_DEV_MODE" in env:
            data["dev_mode"] = _parse_bool(env["JDLENS_DEV_MODE"])
        if env.get("JDLENS_MAX_INPUT_CHARS", "").strip():
            data["max_input_chars"] = int(env["JDLENS_MAX_INPUT_CHARS"])
        return cls(**data)


def get_settings() -> Settings:
    """매번 환경에서 새로 읽는다 (테스트가 monkeypatch로 바꿀 수 있도록 캐시하지 않음)."""
    return Settings.from_env()
