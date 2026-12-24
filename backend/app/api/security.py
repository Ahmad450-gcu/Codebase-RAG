import secrets
import threading
import time
from collections import defaultdict, deque
from fastapi import HTTPException, Request, status

class RateLimiter:
    """Sliding one-minute window per client. In-memory, so per process."""

    def __init__(self, per_minute: int):
        self.per_minute = per_minute
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, client: str) -> None:
        if self.per_minute <= 0:
            return
        now = time.monotonic()
        with self._lock:
            hits = self._hits[client]
            while hits and now - hits[0] > 60:
                hits.popleft()
            if len(hits) >= self.per_minute:
                retry_after = int(60 - (now - hits[0])) + 1
                raise HTTPException(
                    status.HTTP_429_TOO_MANY_REQUESTS, "Rate limit exceeded", headers={"Retry-After": str(retry_after)},
                )
            hits.append(now)

def client_key(request: Request) -> str:
    return request.headers.get("x-api-key") or (request.client.host if request.client else "unknown")

def require_api_key(request: Request) -> None:
    expected = request.app.state.services.settings.api_key
    if not expected:
        return
    provided = request.headers.get("x-api-key", "")
    if not secrets.compare_digest(provided, expected):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing or invalid API key")

def rate_limited(request: Request) -> None:
    require_api_key(request)
    request.app.state.rate_limiter.check(client_key(request))
