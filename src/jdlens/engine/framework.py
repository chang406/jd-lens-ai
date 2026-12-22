"""JD-Lens 내장 판정 기준 읽기 (F14, DECISION A55). 낱말과 이름표는 코드가 아니라 YAML에 둔다.

기준은 `data/frameworks/gap_v1.yaml` 하나다. 규칙을 고치면 version을 올린다. version은 개발 기록과
측정에만 쓰고 화면에는 보이지 않는다. 읽은 뒤에는 고치지 않는다(프로세스 안에서 한 번 읽어 둔다).
"""
from __future__ import annotations

import re
from functools import lru_cache
from importlib import resources
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

DEFAULT_FRAMEWORK = "gap_v1"
DEPTH_LEVELS = (1, 2, 3, 4, 5)
MAX_CUE_CHARS = 30
_Words = list[str]


def _clean(words: list[str]) -> list[str]:
    out: list[str] = []
    for w in words:
        w = str(w).strip().lower()
        if not w or len(w) > MAX_CUE_CHARS:
            raise ValueError(f"단서 낱말은 1~{MAX_CUE_CHARS}자여야 합니다")
        if w not in out:
            out.append(w)
    return out


class DepthCues(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    learn: _Words = Field(min_length=1)
    edu: _Words = Field(min_length=1)
    own: _Words = Field(min_length=1)
    users: _Words = Field(min_length=1)
    improve: _Words = Field(min_length=1)
    metric_units: _Words = Field(min_length=1)
    eval: _Words = Field(default_factory=list)

    @field_validator("*")
    @classmethod
    def _words(cls, v: list[str]) -> list[str]:
        return _clean(v)


class DepthRules(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    labels: dict[int, str]
    meanings: dict[int, str]
    ignore: _Words = Field(default_factory=list)
    cues: DepthCues

    @field_validator("ignore")
    @classmethod
    def _ignore(cls, v: list[str]) -> list[str]:
        return _clean(v)

    @model_validator(mode="after")
    def _all_levels(self) -> "DepthRules":
        for table in (self.labels, self.meanings):
            if tuple(sorted(table)) != DEPTH_LEVELS or not all(v.strip() for v in table.values()):
                raise ValueError("깊이 이름표와 뜻은 1~5가 모두 있어야 합니다")
        return self


class Framework(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: str = Field(pattern=r"^[a-z0-9_]{1,30}$")
    date: str = ""
    depth: DepthRules

    def depth_label(self, level: int | None) -> str:
        """화면·Markdown 이름표. 예: 'L3 독립 구현'. 판정 없음이면 빈칸."""
        return f"L{level} {self.depth.labels[level]}" if level in self.depth.labels else ""


    def depth_guide(self) -> list[tuple[str, str]]:
        """(이름표, 뜻) 얕은 것부터. 화면·Markdown의 "증거 깊이 보는 법"."""
        return [(self.depth_label(n), self.depth.meanings[n]) for n in DEPTH_LEVELS]


def _path(name: str) -> Path | None:
    try:
        ref = resources.files("jdlens.data").joinpath("frameworks", f"{name}.yaml")
        if ref.is_file():
            return Path(str(ref))
    except (ModuleNotFoundError, FileNotFoundError):
        pass
    p = Path(__file__).resolve().parent.parent / "data" / "frameworks" / f"{name}.yaml"
    return p if p.is_file() else None


@lru_cache(maxsize=4)
def _load_cached(name: str) -> Framework:
    if not re.fullmatch(r"[a-z0-9_]+", name):
        raise ValueError(f"판정 기준 이름이 올바르지 않습니다: {name!r}")
    path = _path(name)
    if path is None:
        raise FileNotFoundError(f"판정 기준을 찾을 수 없습니다: {name}")
    return Framework.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def load_framework(name: str = DEFAULT_FRAMEWORK) -> Framework:
    return _load_cached(name)


__all__ = ["DEFAULT_FRAMEWORK", "DEPTH_LEVELS", "DepthCues", "DepthRules", "Framework", "load_framework"]
