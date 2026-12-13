"""IP당 요청 속도 제한 (PRD F11, §8): 메모리 안 슬라이딩 윈도.

프로세스 하나 안에서만 센다 (워커가 여러 개면 워커마다 따로 센다). 저장하는 것은 IP 키와 시각뿐이다.
"""
from __future__ import annotations

import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable


class SlidingWindowLimiter:
    def __init__(
        self,
        limit: int,
        window_s: float = 60.0,
        *,
        max_keys: int = 10_000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if limit < 1:
            raise ValueError("limit은 1 이상")
        self.limit = limit
        self.window_s = window_s
        self.max_keys = max_keys
        self._clock = clock
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = threading.Lock()

    def hit(self, key: str) -> tuple[bool, float]:
        """요청 1건을 센다. (허용 여부, 거부라면 다시 시도까지 남은 초)."""
        now = self._clock()
        cutoff = now - self.window_s
        with self._lock:
            q = self._hits.get(key)
            if q is None:
                q = deque()
                self._hits[key] = q
                while len(self._hits) > self.max_keys:  # 메모리 상한: 가장 오래 안 쓴 키부터 버린다
                    self._hits.popitem(last=False)
            else:
                self._hits.move_to_end(key)
            while q and q[0] <= cutoff:
                q.popleft()
            if len(q) >= self.limit:
                return False, max(0.0, q[0] + self.window_s - now)
            q.append(now)
            return True, 0.0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


def client_key(peer_host: str | None, forwarded_for: str | None, trust_proxy: bool) -> str:
    """속도 제한 키. 프록시를 믿을 때만 X-Forwarded-For를 본다.

    맨 오른쪽 값(우리 프록시가 직접 붙인 값)을 쓴다. 맨 왼쪽은 클라이언트가 마음대로 넣을 수 있다.
    """
    if trust_proxy and forwarded_for:
        parts = [p.strip() for p in forwarded_for.split(",") if p.strip()]
        if parts:
            return parts[-1]
    return peer_host or "unknown"
