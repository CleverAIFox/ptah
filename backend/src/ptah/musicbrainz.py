"""처음 보는 가수 이름을 MusicBrainz에서 찾아 보관함의 같은 가수 후보를 낸다(ADR-0015).

- 처음 보는 이름만, 이름만 보낸다. 요청은 1초에 한 번을 넘지 않고, 앱의 이름과 판,
  저장소 주소를 User-Agent에 적는다(https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting).
- 결과 가운데 이름이나 별칭이 들어온 이름과 `ingest.key`로 똑같은 가수만 쓴다. 검색
  점수로 짐작하지 않는다. 그 가수의 다른 이름(본 이름과 별칭)을 후보로 낸다.
  후보는 화면이 묻는 데만 쓴다. 혼자 합치지 않는다.
- 뒤에서 돈다. 인터넷이 없거나, 503이거나, 시간이 넘으면 그 이름은 후보 없이 넘긴다.
  노래 추가를 막지 않는다.

시험은 `fetch`를 바꿔 끼운다. CI는 진짜 MusicBrainz에 닿지 않는다.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from .classify import UNCHECKED, Unchecked
from .ingest import key
from .update import version

log = logging.getLogger("ptah.musicbrainz")

API = "https://musicbrainz.org/ws/2/artist/"
SITE = "https://github.com/CleverAIFox/ptah"
TIMEOUT = 8
GAP = 1.0  # 요청 사이 최소 초
TRIES = 4  # 잠깐의 실패에 이름마다 묻는 횟수
MAX_WAIT = 60.0  # 다시 묻기 전에 기다리는 가장 긴 초
BUSY = {429, 500, 502, 503, 504}  # 잠깐의 실패: 답으로 기억하지 않는다

type Fetch = Callable[[str], dict[str, Any]]  # 이름 → 검색 결과(JSON)


def agent() -> str:
    """MusicBrainz가 요구하는 User-Agent."""
    return f"Ptah/{version() or 'dev'} ( {SITE} )"


def fetch(name: str) -> dict[str, Any]:
    """MusicBrainz 가수 검색. 이름만 보낸다."""
    q = name.replace("\\", "\\\\").replace('"', '\\"')
    query = urllib.parse.urlencode(
        {"query": f'artist:"{q}" OR alias:"{q}"', "fmt": "json", "limit": 25}
    )
    req = urllib.request.Request(f"{API}?{query}", headers={"User-Agent": agent()})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as res:  # noqa: S310 - 고정 주소
        return json.loads(res.read())


def names_for(name: str, result: dict[str, Any]) -> list[str]:
    """이름이나 별칭이 `name`과 key로 똑같은 가수들의 모든 이름."""
    want = key(name)
    out: list[str] = []
    for artist in result.get("artists", []):
        all_names = [artist.get("name", "")] + [
            a.get("name", "") for a in artist.get("aliases") or []
        ]
        if want not in {key(n) for n in all_names if n}:
            continue
        for n in all_names:
            if n and n not in out:
                out.append(n)
    return out


class Lookup:
    """뒤에서 이름을 하나씩 찾는다. `get`은 기다리지 않는다.

    503, 429, 시간 초과처럼 잠깐의 실패는 답으로 기억하지 않는다. Retry-After가 있으면
    그만큼, 없으면 간격을 늘려 이름마다 `TRIES`번까지 다시 묻는다. 요청 사이는 늘
    `gap`초 이상이다. 그래도 못 물었거나 인터넷이 없으면 「확인하지 못함」으로 두고,
    `again`을 부르면 다시 묻는다. 어느 경우든 노래 추가를 막지 않는다.
    """

    def __init__(
        self,
        fetch: Fetch | None = None,
        gap: float = GAP,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        tries: int = TRIES,
    ) -> None:
        self._fetch, self._gap, self._clock, self._sleep = fetch, gap, clock, sleep
        self._tries = tries
        self._found: dict[str, list[str]] = {}  # key(이름) → 다른 이름들(답)
        self._failed: set[str] = set()  # 다 해도 묻지 못한 이름
        self._queue: list[str] = []
        self._asked: set[str] = set()
        self._lock = threading.Lock()
        self._last = -gap
        self._thread: threading.Thread | None = None
        self.ticks = 0  # 답이 하나 늘 때마다 는다(화면이 다시 읽게)
        self.total = 0  # 이번에 찾기로 한 이름 수

    def get(self, name: str) -> list[str] | Unchecked | None:
        """찾은 다른 이름들. 아직 모르면 None, 확인하지 못했으면 UNCHECKED."""
        k = key(name)
        with self._lock:
            if k in self._found:
                return self._found[k]
            if k in self._failed:
                return UNCHECKED
            if k not in self._asked:
                self._asked.add(k)
                self._queue.append(name)
                self.total += 1
                self._start()
        return None

    def again(self) -> int:
        """확인하지 못한 이름을 다시 묻는다(「다시 확인」). 다시 묻는 수."""
        with self._lock:
            n = len(self._failed)
            self._asked -= self._failed
            self._failed.clear()
            self.ticks += 1
        return n

    def progress(self, waiting: int) -> dict[str, int] | None:
        """`가수 확인 중 12/60`에 쓸 수. 기다리는 이름이 없으면 None."""
        if not waiting:
            return None
        total = max(self.total, waiting)
        return {"done": total - waiting, "total": total}

    def _start(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(
                target=self._run, name="musicbrainz", daemon=True
            )
            self._thread.start()

    def _run(self) -> None:
        while True:
            with self._lock:
                if not self._queue:
                    self._thread = None
                    return
                name = self._queue.pop(0)
            found = self.look(name)
            with self._lock:
                if found is None:
                    self._failed.add(key(name))
                else:
                    self._found[key(name)] = found
                self.ticks += 1

    def _pace(self, at_least: float = 0.0) -> None:
        """요청 사이를 `gap`초(또는 `at_least`초) 이상 띄운다."""
        wait = max(self._last + self._gap - self._clock(), at_least)
        if wait > 0:
            self._sleep(wait)
        self._last = self._clock()

    def look(self, name: str) -> list[str] | None:
        """한 이름을 찾는다. 답이 없으면(확인하지 못함) None."""
        ask = self._fetch or globals()["fetch"]  # 시험이 모듈의 fetch를 막는다
        delay = 0.0
        for attempt in range(self._tries):
            self._pace(delay)
            try:
                return names_for(name, ask(name))
            except urllib.error.HTTPError as e:
                if e.code not in BUSY:
                    log.info("가수 확인을 건너뜀: HTTP %d", e.code)
                    return []  # 묻는 모양이 틀렸다: 다시 물어도 같다
                delay = _retry_after(e) or self._gap * 2 ** (attempt + 1)
            except (TimeoutError, ValueError) as e:
                log.info("가수 확인을 다시 함: %s", type(e).__name__)
                delay = self._gap * 2 ** (attempt + 1)
            except (urllib.error.URLError, OSError) as e:
                if isinstance(getattr(e, "reason", None), TimeoutError):
                    delay = self._gap * 2 ** (attempt + 1)
                    continue
                log.info("가수 확인을 못 함(연결 없음): %s", type(e).__name__)
                return None  # 인터넷이 없다: 다시 물어도 지금은 같다
            delay = min(delay, MAX_WAIT)
        log.info("가수 확인을 못 함: %d번 물었어요", self._tries)
        return None

    def wait(self, timeout: float = 5.0) -> None:
        """시험용: 걸린 찾기가 끝날 때까지 기다린다."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self._lock:
                if not self._queue and self._thread is None:
                    return
            time.sleep(0.01)


def _retry_after(e: urllib.error.HTTPError) -> float | None:
    """Retry-After의 초. 없거나 날짜 모양이면 None."""
    value = e.headers.get("Retry-After") if e.headers else None
    try:
        return min(float(value), MAX_WAIT) if value else None
    except ValueError:
        return None
