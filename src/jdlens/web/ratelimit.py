"""IP당 요청 속도 제한 (PRD F11, §8): 메모리 안 슬라이딩 윈도.

프로세스 하나 안에서만 센다 (워커가 여러 개면 워커마다 따로 센다). 저장하는 것은 IP 키와 시각뿐이다.
"""
from __future__ import annotations

import ipaddress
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
        self._overflow: deque[float] = deque()  # 표가 활성 키로 가득 찼을 때 새 키들이 함께 쓰는 버킷
        self._lock = threading.Lock()

    def hit(self, key: str) -> tuple[bool, float]:
        """요청 1건을 센다. (허용 여부, 거부라면 다시 시도까지 남은 초).

        키 표가 가득 차면 창 안에 기록이 없는(쉬는) 키만 버린다. 그래도 자리가 없으면 새 키는 모두
        공용 넘침 버킷 하나를 함께 쓴다 — 키를 계속 바꿔 가며(IPv6 주소 돌리기 등) 표를 밀어내도
        이미 제한에 걸린 키가 풀리지 않고, 새 키들은 합쳐서 limit 이상 통과하지 못한다.
        """
        now = self._clock()
        cutoff = now - self.window_s
        with self._lock:
            q = self._hits.get(key)
            if q is None:
                self._evict_idle(cutoff)
                if len(self._hits) >= self.max_keys:
                    q = self._overflow
                else:
                    q = deque()
                    self._hits[key] = q
            else:
                self._hits.move_to_end(key)
            while q and q[0] <= cutoff:
                q.popleft()
            if len(q) >= self.limit:
                return False, max(0.0, q[0] + self.window_s - now)
            q.append(now)
            return True, 0.0

    def _evict_idle(self, cutoff: float) -> None:
        # 표는 마지막 사용 순서다. 맨 앞 키가 창 안에 기록이 있으면 나머지도 모두 있다 → 거기서 멈춘다.
        while self._hits:
            first = next(iter(self._hits))
            q = self._hits[first]
            if q and q[-1] > cutoff:
                break
            del self._hits[first]

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
            self._overflow.clear()


def client_key(peer_host: str | None, forwarded_for: str | None, trust_proxy: bool) -> str:
    """속도 제한 키. 프록시를 믿을 때만 X-Forwarded-For를 본다.

    맨 오른쪽 값(우리 프록시가 직접 붙인 값)을 쓴다. 맨 왼쪽은 클라이언트가 마음대로 넣을 수 있다.
    IPv6는 /64 단위로 묶는다 (한 가입자가 보통 /64 전체를 받아 주소를 마음대로 바꿀 수 있다).
    """
    raw = peer_host
    if trust_proxy and forwarded_for:
        parts = [p.strip() for p in forwarded_for.split(",") if p.strip()]
        if parts:
            raw = parts[-1]
    return _normalize_ip(raw) if raw else "unknown"


def _normalize_ip(value: str) -> str:
    try:
        ip = ipaddress.ip_address(value.strip().strip("[]").split("%")[0])
    except ValueError:
        return value
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.IPv6Network(f"{ip}/64", strict=False))
    return str(ip)
