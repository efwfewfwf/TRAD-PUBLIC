import asyncio
import json
import weakref

from starlette.types import ASGIApp, Receive, Scope, Send

HEAVY_PREFIXES = ("/api/backtest",)


class HeavyWorkLimiter:
    def __init__(
        self,
        app: ASGIApp,
        *,
        limit: int = 2,
        max_waiting: int = 2,
        prefixes: tuple[str, ...] = HEAVY_PREFIXES,
    ) -> None:
        self.app = app
        self.limit = max(1, limit)
        self.max_waiting = max(0, max_waiting)
        self.prefixes = prefixes
        # 每個事件迴圈各一份（測試會開很多個迴圈）
        self._state: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, list[int]] = (
            weakref.WeakKeyDictionary()
        )
        self._sems: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
            weakref.WeakKeyDictionary()
        )

    def _is_heavy(self, scope: Scope) -> bool:
        return (
            scope["type"] == "http"
            and scope.get("method") == "POST"
            and str(scope.get("path", "")).startswith(self.prefixes)
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not self._is_heavy(scope):
            await self.app(scope, receive, send)
            return
        loop = asyncio.get_running_loop()
        sem = self._sems.setdefault(loop, asyncio.Semaphore(self.limit))
        waiting = self._state.setdefault(loop, [0])
        if sem.locked() and waiting[0] >= self.max_waiting:
            await _busy(send)
            return
        waiting[0] += 1
        try:
            await sem.acquire()
        finally:
            waiting[0] -= 1
        try:
            await self.app(scope, receive, send)
        finally:
            sem.release()


async def _busy(send: Send) -> None:
    body = json.dumps(
        {"detail": "研究運算忙碌中（同時能跑的數量已滿），請等前面的跑完再試。"},
        ensure_ascii=False,
    ).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": 429,
            "headers": [
                (b"content-type", b"application/json; charset=utf-8"),
                (b"content-length", str(len(body)).encode()),
                (b"retry-after", b"5"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
