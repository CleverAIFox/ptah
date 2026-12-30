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
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from .ingest import key
from .update import version

log = logging.getLogger("ptah.musicbrainz")

API = "https://musicbrainz.org/ws/2/artist/"
SITE = "https://github.com/CleverAIFox/ptah"
TIMEOUT = 8
GAP = 1.0  # 요청 사이 최소 초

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
    """뒤에서 이름을 하나씩 찾는다. `get`은 기다리지 않는다."""

    def __init__(
        self,
        fetch: Fetch | None = None,
        gap: float = GAP,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._fetch, self._gap, self._clock, self._sleep = fetch, gap, clock, sleep
        self._found: dict[str, list[str]] = {}  # key(이름) → 다른 이름들
        self._queue: list[str] = []
        self._asked: set[str] = set()
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._last = -gap
        self._thread: threading.Thread | None = None
        self.ticks = 0  # 답이 하나 늘 때마다 는다(화면이 다시 읽게)
        self.total = 0  # 이번에 찾기로 한 이름 수

    def get(self, name: str) -> list[str] | None:
        """찾은 다른 이름들. 아직 모르면 None을 돌려주고 찾기를 건다."""
        k = key(name)
        with self._lock:
            if k in self._found:
                return self._found[k]
            if k not in self._asked:
                self._asked.add(k)
                self._queue.append(name)
                self.total += 1
                self._start()
        self._wake.set()
        return None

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
                    self._wake.clear()
                    self._thread = None
                    return
                name = self._queue.pop(0)
            wait = self._last + self._gap - self._clock()
            if wait > 0:
                self._sleep(wait)
            self._last = self._clock()
            found = self.look(name)
            with self._lock:
                self._found[key(name)] = found
                self.ticks += 1

    def look(self, name: str) -> list[str]:
        """한 이름을 찾는다. 어떤 실패든 후보 없음으로 넘긴다."""
        try:
            ask = self._fetch or globals()["fetch"]  # 시험이 모듈의 fetch를 막는다
            return names_for(name, ask(name))
        except Exception as e:  # noqa: BLE001 - 노래 추가를 막지 않는다
            log.info("가수 확인을 건너뜀: %s", type(e).__name__)
            return []

    def wait(self, timeout: float = 5.0) -> None:
        """시험용: 걸린 찾기가 끝날 때까지 기다린다."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self._lock:
                if not self._queue and self._thread is None:
                    return
            time.sleep(0.01)
