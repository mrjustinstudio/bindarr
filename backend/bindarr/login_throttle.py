"""Wrong-password limit for the sign-in form.

Once Bindarr is reachable from the internet, the login endpoint is the one
place a stranger can guess at. Wrong passwords slow down whoever makes them
instead of locking anyone out: a client gets ``free`` wrong passwords within
``window`` seconds, then must wait before each next try, the wait doubling
every time (1 s, 2 s, 4 s ...) up to ``cap``. A correct password clears that
client's count.

There's no limit for everybody at once: a stranger guessing from many
addresses could otherwise keep the owner out. api/security.py keeps a second
throttle keyed by the account name, with a short cap, so guesses spread over
many addresses at one account still slow to one a minute.

State lives in memory on the app (``app.state.login_throttle``): a restart
forgets it, which is fine for a home server app.
"""

from __future__ import annotations

import time
from collections import deque
from threading import Lock

FREE_TRIES = 5
WINDOW_SECONDS = 15 * 60
CAP_SECONDS = 15 * 60
FIRST_WAIT_SECONDS = 1.0


class LoginThrottle:
    def __init__(
        self,
        *,
        free: int = FREE_TRIES,
        window: float = WINDOW_SECONDS,
        cap: float = CAP_SECONDS,
        first_wait: float = FIRST_WAIT_SECONDS,
        clock=time.monotonic,
    ) -> None:
        self.free = free
        self.window = window
        self.cap = cap
        self.first_wait = first_wait
        self._clock = clock
        self._fails: dict[str, deque[float]] = {}
        self._wait_until: dict[str, float] = {}
        self._lock = Lock()

    def _prune(self, q: deque[float], now: float) -> None:
        while q and now - q[0] > self.window:
            q.popleft()

    def retry_after(self, client: str) -> int:
        """Seconds until ``client`` may try again; 0 when it may now."""
        now = self._clock()
        with self._lock:
            return max(0, int(self._wait_until.get(client, 0.0) - now + 0.999))

    def failed(self, client: str) -> None:
        now = self._clock()
        with self._lock:
            q = self._fails.setdefault(client, deque())
            q.append(now)
            self._prune(q, now)
            over = len(q) - self.free
            if over >= 0:
                self._wait_until[client] = now + min(self.cap, self.first_wait * (2 ** min(over, 30)))
            # Forget clients whose last failure has aged out, so the table
            # can't grow without bound.
            for key in [k for k, v in self._fails.items() if not v or now - v[-1] > self.window]:
                if key != client:
                    del self._fails[key]
            for key in [k for k, t in self._wait_until.items() if t <= now and k != client]:
                del self._wait_until[key]

    def succeeded(self, client: str) -> None:
        with self._lock:
            self._fails.pop(client, None)
            self._wait_until.pop(client, None)
