"""회사 동향(F7)에 쓸 기사: 먼저 찾는 사이트, 기사 거르기, 회사별 하루 재사용 (A48).

네트워크와 LLM을 쓰지 않는다. 검색·열기는 provider, 순서는 enrich.ai_trends가 맡는다.
"""
from __future__ import annotations

import copy
import re
import threading
from collections import OrderedDict
from collections.abc import Iterable, Mapping
from datetime import date, datetime, timedelta
from typing import Any, Generic, TypeVar

from jdlens.verify import MAX_AGE_MONTHS, months_before

# 먼저 찾는 국내 매체. 기사가 열리고(robots 허용) 날짜가 읽히는 곳만 넣는다 (2026-12-16 fetch_url로 확인).
# 하위 도메인은 자동으로 포함된다 (m.etnews.com 등).
NEWS_SITES: tuple[str, ...] = (
    "venturesquare.net",
    "wowtale.net",
    "besuccess.com",
    "byline.network",
    "mt.co.kr",
    "etnews.com",
    "ddaily.co.kr",
)

MAX_CACHED_COMPANIES = 200


_AGO_RE = re.compile(r"(\d{1,5}) (minute|hour|day|week|month|year)s? ago")
_AGO_DAYS = {"minute": 0, "hour": 0, "day": 1, "week": 7, "month": 30, "year": 365}


def parse_page_age(value: Any, today: date) -> date | None:
    """검색 결과의 page_age("58 days ago", "April 30, 2025", "2025-04-30"). 모르는 모양이면 None."""
    text = str(value or "").strip()[:40]
    if m := _AGO_RE.fullmatch(text):
        return today - timedelta(days=min(int(m[1]) * _AGO_DAYS[m[2]], 36_500))
    for fmt, part in (("%Y-%m-%d", text[:10]), ("%B %d, %Y", text), ("%b %d, %Y", text)):
        try:
            return datetime.strptime(part, fmt).date()
        except ValueError:
            continue
    return None


def recent_results(results: Iterable[Mapping[str, Any]], today: date) -> list[dict]:
    """검색 결과에서 날짜가 12개월을 넘은 것을 빼고, 남은 것의 page_age를 YYYY-MM-DD로 맞춘다.
    날짜를 모르면 남긴다 (페이지를 열어 확인한다)."""
    out: list[dict] = []
    for r in results:
        age = parse_page_age(r.get("page_age"), today)
        if age is None:
            out.append(dict(r))
        elif age >= months_before(today, MAX_AGE_MONTHS):
            out.append({**r, "page_age": age.isoformat()})
    return out


def usable(page: Mapping[str, Any], today: date) -> bool:
    """V3에서 버려질 기사(날짜 없음, 12개월 초과)는 요약하기 전에 뺀다. 판정 기준은 V3와 같다."""
    published = page.get("published_at")
    if isinstance(published, str):
        published = parse_page_age(published, today)
    if isinstance(published, datetime):
        published = published.date()
    return bool(page.get("text")) and published is not None and published >= months_before(today, MAX_AGE_MONTHS)


MIN_NAME_MENTIONS = 2  # 한 번만 나오면 여러 회사를 모은 기사이거나 스쳐 가는 언급일 때가 많다
_CORP_RE = re.compile(r"주식회사|유한회사|\(주\)|㈜|\(유\)")


def squash(text: str) -> str:
    return "".join(text.split()).casefold()


def is_about(company: str, title: str, text: str) -> bool:
    """기사가 이 회사 이야기인가: 이름이 제목에 있거나 본문에 두 번 이상 나온다. "가나(GANA)"는 둘 중 하나면 된다.
    검색이 이름이 비슷한 다른 회사의 기사를 돌려주는 일이 있어, 모델의 판단과 별도로 코드가 본다."""
    names = [squash(n) for n in re.split(r"[()\[\]/,]", _CORP_RE.sub(" ", company[:100]))]
    head, body = squash(title), squash(text)
    return any(len(n) >= 2 and (n in head or body.count(n) >= MIN_NAME_MENTIONS) for n in names)


V = TypeVar("V")


class DayCache(Generic[V]):
    """회사별로 찾은 공개 자료를 같은 날 다시 쓴다. 메모리에만 두고, 날이 바뀌면 버린다. 스레드 안전.

    공개 페이지만 담는다. 공고·내 자료·가설은 담지 않는다 (가설은 공고마다 새로 쓴다).
    """

    def __init__(self, max_companies: int = MAX_CACHED_COMPANIES) -> None:
        self._lock = threading.Lock()
        self._max = max_companies
        self._items: OrderedDict[str, tuple[date, V]] = OrderedDict()

    @staticmethod
    def _key(company: str) -> str:
        return squash(company)

    def get(self, company: str, today: date) -> V | None:
        with self._lock:
            hit = self._items.get(self._key(company))
            if hit is None or hit[0] != today:
                return None
            return copy.deepcopy(hit[1])

    def put(self, company: str, today: date, value: V) -> None:
        if not value:  # 못 찾은 것은 기억하지 않는다 (잠깐의 오류일 수 있다)
            return
        with self._lock:
            key = self._key(company)
            self._items[key] = (today, copy.deepcopy(value))
            self._items.move_to_end(key)
            while len(self._items) > self._max:
                self._items.popitem(last=False)


class NewsCache(DayCache[dict[str, dict]]):
    """회사 동향 기사: 주소 → 연 페이지 (A48)."""
