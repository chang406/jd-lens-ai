"""직무 기준선 (PRD F2): YAML을 읽어 `Baseline`으로 만들고, 문장 매칭 도구를 제공한다.

매칭 규칙
- 비교는 소문자로 한다.
- 한글이 들어간 키워드는 부분 문자열로 맞춘다.
- 영문 키워드는 단어 경계로 맞춘다: 앞뒤가 영문자·숫자가 아니어야 한다
  ("git"은 "digital"에 걸리지 않고, "Python을"에는 걸린다). 끝의 복수형 s/es 는 허용한다.
- 키워드 끝의 "*"는 접두어 매칭이다 ("collaborat*" → collaborate, collaboration).
"""
from __future__ import annotations

import re
from functools import lru_cache
from importlib import resources
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, PrivateAttr

_HANGUL = re.compile(r"[가-힣ㄱ-ㆎ]")
_WS = re.compile(r"\s+")


def normalize(text: str) -> str:
    """소문자 + 공백 하나로."""
    return _WS.sub(" ", text).strip().lower()


def has_hangul(text: str) -> bool:
    return bool(_HANGUL.search(text))


def compile_keyword(kw: str) -> re.Pattern[str]:
    """키워드 하나를 정규식으로. 한글 포함 → 부분 문자열, 영문 → 단어 경계."""
    kw = normalize(kw)
    prefix = kw.endswith("*")
    core = kw.rstrip("*")
    if has_hangul(core):
        return re.compile(re.escape(core))
    body = re.escape(core).replace(r"\ ", r"\s+")
    tail = r"[a-z0-9\-']*" if prefix else r"(?:s|es)?"
    return re.compile(rf"(?<![a-z0-9]){body}{tail}(?![a-z0-9])")


class Matcher:
    """키워드 목록 하나에 대한 매처. 원래 키워드(소문자, '*' 제거) 를 돌려준다."""

    def __init__(self, words: list[str]):
        seen: dict[str, re.Pattern[str]] = {}
        for w in words:
            key = normalize(w).rstrip("*")
            if key and key not in seen:
                seen[key] = compile_keyword(w)
        self._items = list(seen.items())

    def find(self, text: str) -> list[str]:
        """text 안에서 걸린 키워드 (목록 순서)."""
        t = normalize(text)
        return [k for k, rx in self._items if rx.search(t)]

    def spans(self, text: str) -> list[tuple[int, int, str]]:
        """(시작, 끝, 키워드) 목록. text 는 normalize 된 문자열이어야 한다."""
        out: list[tuple[int, int, str]] = []
        for k, rx in self._items:
            for m in rx.finditer(text):
                out.append((m.start(), m.end(), k))
        out.sort()
        return out

    def any(self, text: str) -> bool:
        t = normalize(text)
        return any(rx.search(t) for _, rx in self._items)

    def first(self, text: str) -> str | None:
        found = self.find(text)
        return found[0] if found else None


class CommonItem(BaseModel):
    item: str
    keywords: list[str] = Field(default_factory=list)
    patterns: list[str] = Field(default_factory=list, description="정규식 (소문자 문장에 적용)")


class Concept(BaseModel):
    """개념 동의어 묶음 (진단·대화). deliverable 이면 '만드는 결과물' 개념이다."""

    name: str
    terms: list[str] = Field(default_factory=list)
    deliverable: bool = False


class Baseline(BaseModel):
    name: str
    role: str = ""
    emphasis_words: list[str] = Field(default_factory=list)
    deliverable_words: list[str] = Field(default_factory=list)
    making_words: list[str] = Field(default_factory=list)
    generic_making_phrases: list[str] = Field(default_factory=list)
    context_words: list[str] = Field(default_factory=list)
    domain_words: list[str] = Field(default_factory=list)
    value_words: list[str] = Field(default_factory=list)
    info_markers: dict[str, list[str]] = Field(default_factory=dict)
    heading_words: list[str] = Field(default_factory=list)
    requirement_cues: list[str] = Field(default_factory=list)
    role_markers: list[str] = Field(default_factory=list)
    duty_verbs: list[str] = Field(default_factory=list)
    common_items: list[CommonItem] = Field(default_factory=list)
    known_common_tech: list[str] = Field(default_factory=list)
    generic_english_words: list[str] = Field(default_factory=list)
    concepts: list[Concept] = Field(default_factory=list)
    soft_items: list[str] = Field(default_factory=list)

    _m: dict[str, Matcher] = PrivateAttr(default_factory=dict)
    _items: list[tuple[str, Matcher, list[re.Pattern[str]]]] = PrivateAttr(default_factory=list)
    _info: dict[str, Matcher] = PrivateAttr(default_factory=dict)
    _known_tokens: set[str] = PrivateAttr(default_factory=set)
    _known_prefixes: tuple[str, ...] = PrivateAttr(default_factory=tuple)
    _concepts: list[tuple[Concept, Matcher]] = PrivateAttr(default_factory=list)

    def model_post_init(self, __context: object) -> None:
        for f in (
            "emphasis_words", "deliverable_words", "making_words", "generic_making_phrases",
            "context_words", "domain_words", "value_words", "heading_words",
            "requirement_cues", "role_markers", "duty_verbs",
        ):
            self._m[f] = Matcher(getattr(self, f))
        self._info = {cat: Matcher(ws) for cat, ws in self.info_markers.items()}
        self._concepts = [(c, Matcher(c.terms)) for c in self.concepts]
        self._items = [
            (ci.item, Matcher(ci.keywords), [re.compile(p) for p in ci.patterns])
            for ci in self.common_items
        ]
        # 기술 이름 후보에서 뺄 영문 토큰: 기준선 기술 + 일반 단어 + 모든 영문 키워드의 낱말
        known: set[str] = set()
        prefixes: set[str] = set()
        all_words: list[str] = list(self.known_common_tech) + list(self.generic_english_words)
        for ci in self.common_items:
            all_words += ci.keywords
        for f in ("emphasis_words", "deliverable_words", "making_words", "context_words",
                  "domain_words", "value_words", "heading_words", "requirement_cues",
                  "role_markers", "duty_verbs"):
            all_words += getattr(self, f)
        for ws in self.info_markers.values():
            all_words += ws
        for w in all_words:
            w = normalize(w)
            if has_hangul(w):
                continue
            if w.endswith("*"):
                prefixes.add(w.rstrip("*"))
                continue
            known.add(w)
            for part in re.split(r"[\s/]+", w):
                if part:
                    known.add(part)
        self._known_tokens = known
        self._known_prefixes = tuple(sorted(p for p in prefixes if len(p) >= 3))

    # ---------------- 매처 ----------------
    def matcher(self, field: str) -> Matcher:
        return self._m[field]

    def find(self, field: str, text: str) -> list[str]:
        return self._m[field].find(text)

    def concepts_in(self, text: str) -> list[str]:
        """text 에 나온 개념 이름 (YAML 순서)."""
        return [c.name for c, m in self._concepts if m.any(text)]

    def concept_terms(self, name: str) -> list[str]:
        """개념의 말 목록 (소문자, '*' 제거)."""
        for c, _ in self._concepts:
            if c.name == name:
                return [normalize(t).rstrip("*") for t in c.terms]
        return []

    def concept_matcher(self, name: str) -> Matcher | None:
        for c, m in self._concepts:
            if c.name == name:
                return m
        return None

    def is_deliverable_concept(self, name: str) -> bool:
        return any(c.name == name and c.deliverable for c, _ in self._concepts)

    def concepts_of_term(self, term: str) -> list[str]:
        """낱말 하나가 속한 개념 이름들 (낱말 전체가 개념의 말과 맞을 때)."""
        t = normalize(term)
        return [c.name for c, m in self._concepts if any(s == 0 and e == len(t) for s, e, _ in m.spans(t))]

    def info_categories(self, text: str) -> dict[str, list[str]]:
        """정보 표시어 범주별로 걸린 키워드."""
        out: dict[str, list[str]] = {}
        for cat, m in self._info.items():
            hits = m.find(text)
            if hits:
                out[cat] = hits
        return out

    def match_common(self, text: str) -> list[str]:
        """걸린 공통 항목 이름 (YAML 순서)."""
        t = normalize(text)
        out: list[str] = []
        for name, m, pats in self._items:
            if m.any(t) or any(p.search(t) for p in pats):
                out.append(name)
        return out

    def common_hits(self, text: str) -> dict[str, list[str]]:
        """공통 항목별로 걸린 키워드 (설명용)."""
        t = normalize(text)
        out: dict[str, list[str]] = {}
        for name, m, pats in self._items:
            hits = m.find(t) + [p.pattern for p in pats if p.search(t)]
            if hits:
                out[name] = hits
        return out

    def is_known_token(self, token: str) -> bool:
        """영문 토큰이 기준선 기술·일반 단어인가 (기준선에 없는 기술명 판단용)."""
        t = token.lower().strip(".-+")
        if not t or len(t) <= 1:
            return True
        if t in self._known_tokens:
            return True
        for suf in ("s", "es", "ing", "ed", "er", "ers"):
            if t.endswith(suf) and t[: -len(suf)] in self._known_tokens:
                return True
        return t.startswith(self._known_prefixes) if self._known_prefixes else False


def _baseline_path(name: str) -> Path | None:
    try:
        ref = resources.files("jdlens.data").joinpath("baselines", f"{name}.yaml")
        if ref.is_file():
            return Path(str(ref))
    except (ModuleNotFoundError, FileNotFoundError):
        pass
    p = Path(__file__).resolve().parent.parent / "data" / "baselines" / f"{name}.yaml"
    return p if p.is_file() else None


@lru_cache(maxsize=8)
def _load_cached(name: str) -> Baseline:
    if not re.fullmatch(r"[a-z0-9_]+", name):
        raise ValueError(f"기준선 이름이 올바르지 않습니다: {name!r}")
    path = _baseline_path(name)
    if path is None:
        raise FileNotFoundError(f"기준선을 찾을 수 없습니다: {name}")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return Baseline.model_validate(data)


def load_baseline(name: str = "ai_infra") -> Baseline:
    """기준선 YAML을 읽는다 (프로세스 안에서 캐시). 읽기 전용으로 다룬다."""
    return _load_cached(name)
