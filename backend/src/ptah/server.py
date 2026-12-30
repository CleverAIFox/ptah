"""화면이 부르는 서버(ADR-0013). 같은 맥 안(127.0.0.1)에서만 받는다.

- 이 서버가 DB와 Object Storage에 바로 붙는다.
  화면(JS)에는 열쇠도 서명한 주소도 가지 않는다.
- 재생은 범위 요청을 Object Storage에 그대로 넘겨 206으로 답한다. 디스크에 두지 않는다.
- 앨범아트는 DB에서 읽어 메모리에만 둔다. 웹뷰가 디스크에 두지 않게 no-store로 준다.
- 다른 웹 페이지가 보내는 쓰기 요청과 다른 이름(`Host`)으로 들어온 요청은 거부한다.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import logging
import os
import re
import subprocess
import threading
import time
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import batch, classify, edits, golden, jobs, mp3, musicbrainz, resample, together
from .context import Context
from .ingest import Basket, Entry, Plan, Problem, mp3_seconds, parse_length, view
from .judge import JUDGE_VERSION, undo
from .layout import LAYOUT_VERSION, space
from .library import DB_WARN, Change, EditRow, LibraryProblem
from .lyrics import RULE_VERSION
from .objects import ObjectProblem
from .oracle import WAKING, Asleep, Offline, is_offline
from .polish import CHECK_VERSION, POLISH_VERSION

HOST = "127.0.0.1"
PORT = int(os.environ.get("PTAH_PORT", "8433"))
DEV_ORIGINS = [o for o in os.environ.get("PTAH_DEV_ORIGIN", "").split(",") if o]
log = logging.getLogger("ptah.server")
FILE_MISSING = (
    "고른 파일을 찾지 못했어요. 파일이 그 자리에 있는지 보고 다시 골라 주세요"
)
UNEXPECTED = (
    "예상하지 못한 문제로 멈췄어요. 기록을 남겼어요. "
    "다시 해 보고, 또 그러면 알려 주세요"
)
OFFLINE = "인터넷에 연결되지 않았어요"
SCREEN = Path(
    os.environ.get("PTAH_SCREEN") or Path(__file__).parents[3] / "frontend" / "dist"
)
_SAFE = {"GET", "HEAD", "OPTIONS"}
_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")
NO_STORE = {"Cache-Control": "no-store"}


def made_label(model: str) -> str:
    """다듬은 가사에 적는 판과 모델."""
    versions = f"규칙{RULE_VERSION} 줄{LAYOUT_VERSION} 교정{POLISH_VERSION}"
    return f"{versions} 검사{CHECK_VERSION} 판정{JUDGE_VERSION} {model}"


def _names(port: int) -> tuple[set[str], set[str]]:
    hosts = {f"{h}:{port}" for h in ("127.0.0.1", "localhost")}
    origins = {f"http://{h}" for h in hosts} | set(DEV_ORIGINS)
    return hosts | {h.removeprefix("http://") for h in DEV_ORIGINS}, origins


@dataclass
class Job:
    """오래 걸리는 일 하나. 화면은 단계와 진행만 사람 말로 보인다."""

    command: str
    code: int | None = None
    step: int = 0  # 곡 넣기의 단계(1~7). 다른 일은 0
    stage: str = ""
    current: str = ""
    done: int = 0
    total: int | None = None
    problems: list[str] = field(default_factory=list)
    message: str = ""  # 끝났을 때 보일 한 줄
    left: list[str] = field(default_factory=list)  # 지우지 못하고 남은 것
    parts: list[dict[str, object]] = field(default_factory=list)  # 일마다의 결과

    def progress(self, step: int, stage: str, done: int, total: int, text: str) -> None:
        """batch.Progress와 같은 모양."""
        self.step, self.stage = step, stage
        self.done, self.total, self.current = done, total, text

    def view(self) -> dict[str, object]:
        """화면에 주는 모양(api.ts의 Job)."""
        keys = (
            "command",
            "code",
            "step",
            "stage",
            "current",
            "done",
            "total",
            "problems",
            "message",
            "left",
            "parts",
        )
        return {k: getattr(self, k) for k in keys}


class Window(Protocol):
    """맥 앱의 창. `ptah serve`로 브라우저에서 열 때는 없다."""

    def quit(self, when: str) -> None:
        """after: 하던 일이 끝나면 끈다. now: 지금 끈다. cancel: 끄지 않는다."""

    def front(self) -> None:
        """창을 앞으로 가져온다."""

    def update(self) -> dict[str, object]:
        """새 판이 있는지."""
        ...

    def install(self) -> dict[str, object]:
        """새 판으로 바꾼다."""
        ...


# ── 요청의 모양
class Ids(BaseModel):
    """곡 번호들."""

    ids: list[int]


class UndoBody(BaseModel):
    """되돌릴 번호. 화면이 받은 그 번호를 보낸다(두 번 보내도 한 번만 된다)."""

    id: int


class EditBody(BaseModel):
    """고칠 값. 빈 칸(None)은 그대로 둔다. 앨범아트는 base64."""

    ids: list[int]
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    length: str | None = None
    source: Literal["애플", "벅스"] | None = None
    lyrics: str | None = None
    art: str | None = None
    mp3: bool = False  # 수정 창에서 고른 mp3로 바꾼다(한 곡만)


class DropTo(BaseModel):
    """창에 놓은 파일이 갈 곳. 수정 창이 열려 있으면 그 창의 mp3 칸이다."""

    edit: bool


class Name(BaseModel):
    """플레이리스트 이름."""

    name: str


class Order(BaseModel):
    """플레이리스트의 곡과 차례."""

    ids: list[int]


class Verdict(BaseModel):
    """확인 필요에서 고른 답."""

    track_id: int
    line: int
    before: str
    after: str
    right: bool


class Paste(BaseModel):
    """붙여 넣은 곡 정보나 가사."""

    kind: Literal["list", "lyrics"]
    text: str


class Pick(BaseModel):
    """칸마다 파일 고르기."""

    kind: Literal["mp3", "list", "art", "lyrics"]


class Hint(BaseModel):
    """놓은 파일 이름과 떨어진 칸."""

    kind: Literal["mp3", "list", "art", "lyrics"]
    names: list[str]


class Line(BaseModel):
    """곡 한 줄의 네 칸과 출처."""

    title: str
    artist: str
    album: str
    length: str
    source: Literal["애플", "벅스"] = "애플"
    lyrics: str = ""

    def entry(self) -> Entry:
        """칸을 다듬어 Entry로."""
        title, artist, album = (
            v.strip() for v in (self.title, self.artist, self.album)
        )
        if not (title and artist and album):
            raise Problem("곡명, 가수, 앨범 중 빈칸이 있어요")
        return Entry(title, artist, album, parse_length(self.length), self.source)


class Answer(BaseModel):
    """정할 것의 답. value가 없으면 답을 지운다."""

    id: str
    value: str | None = None


class Keep(BaseModel):
    """표기 바꾸기의 그대로 두기."""

    id: str
    keep: bool


class Assign(BaseModel):
    """짝이 없는 파일을 곡에 붙인다."""

    file: str
    song: str


class SongKey(BaseModel):
    """넣기 계획의 곡."""

    song: str


class FileId(BaseModel):
    """넣기 계획의 파일."""

    file: str


class Quit(BaseModel):
    """창을 닫을 때 고른 것."""

    when: Literal["after", "now", "cancel"]


class Folder(BaseModel):
    """다운로드할 곡. all이면 전부."""

    ids: list[int] = []
    all: bool = False


def _osascript(script: str) -> str | None:
    done = subprocess.run(
        ["osascript", "-e", script], capture_output=True, text=True, check=False
    )
    return None if done.returncode else (done.stdout.strip() or None)


def _quote(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def choose_folder(prompt: str) -> str | None:
    """맥의 폴더 창. 웹 페이지는 고른 폴더의 전체 경로를 모른다(ADR-0004)."""
    return _osascript(f"POSIX path of (choose folder with prompt {_quote(prompt)})")


def choose_files(prompt: str, kinds: tuple[str, ...] = ()) -> list[Path]:
    """맥의 파일 창. 고르지 않으면 빈 목록."""
    types = ""
    if kinds:
        types = " of type {" + ", ".join(_quote(k) for k in kinds) + "}"
    script = (
        f"set picked to choose file with prompt {_quote(prompt)}{types}"
        " with multiple selections allowed\n"
        'set out to ""\n'
        "repeat with f in picked\n"
        "set out to out & POSIX path of f & linefeed\n"
        "end repeat\n"
        "out"
    )
    found = _osascript(script)
    return [Path(line) for line in found.splitlines() if line] if found else []


_KINDS = {
    "mp3": ("노래(mp3)를 고르세요", ("mp3",)),
    "list": ("곡 정보(txt)를 고르세요", ("txt",)),
    "art": ("앨범아트를 고르세요", ("jpg", "jpeg", "jfif", "png")),
    "lyrics": ("가사(txt)를 고르세요", ("txt",)),
}


def _song(r: dict[str, Any]) -> dict[str, object]:
    return {
        "id": r["track_id"],
        "title": r["title"],
        "artist": r["artist"],
        "album": r["album"],
        "albumId": r["album_id"],
        "seconds": r["seconds"],
        # 그림이 바뀌면 주소도 바뀐다(지문의 앞부분)
        "art": f"/api/art/{r['album_id']}?v={str(r['art_sha256'])[:12]}",
        "verified": bool(r["verified"]),
    }


Opener = Callable[[Callable[[str, float], None]], Context]


def _listen_folder(where: edits.Where) -> Path:
    """노래 추가 표가 mp3를 48kHz로 맞춰 보는 자리. 잰 뒤 바로 지운다."""
    folder = (where.work_dir or jobs.WORK) / "듣기"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    return folder


def create_app(
    open_context: Opener,
    port: int = PORT,
    window: Window | None = None,
    tools: Callable[[Context, Job], batch.Tools] | None = None,
    where: edits.Where | None = None,
    hints: Any = None,
) -> FastAPI:
    """서버를 만든다. 보관함은 `open_context`가 연다(깨우기 포함, 따로 도는 줄에서)."""
    app = FastAPI(title="Ptah", docs_url=None, redoc_url=None, openapi_url=None)
    where = where or edits.Where()
    hints = hints or musicbrainz.Lookup()  # 처음 보는 가수의 후보(ADR-0015)
    hosts, origins = _names(port)
    basket = Basket()
    app.state.basket = basket
    # 수정 창의 mp3 칸: 창이 열려 있는 동안 놓은 mp3는 넣기 바구니가 아니라 여기로 간다
    swap: dict[str, Path | None] = {"mp3": None}
    app.state.drop_to_edit = False

    def dropped(paths: list[Path]) -> None:
        mp3s = [p for p in paths if p.suffix.lower() == ".mp3"]
        if app.state.drop_to_edit:
            if mp3s:
                swap["mp3"] = mp3s[0]
            return
        basket.add_paths(paths)

    app.state.dropped = dropped
    jobs: dict[str, Job | None] = {"job": None}
    lock = threading.Lock()
    stop = threading.Event()
    opened: dict[str, Any] = {
        "ctx": None,
        "state": "opening",
        "text": "",
        "done": 0.0,
        "error": "",
    }

    def opening() -> None:
        def say(text: str, done: float) -> None:
            opened.update(state="waking", text=text, done=done)

        try:
            ctx = open_context(say)
            opened.update(ctx=ctx, state="ready", text="", error="")
            ctx.on_open(where)
            saved_batches()
        except Offline:
            opened.update(state="offline", text=OFFLINE)
        except Asleep as e:
            opened.update(state="asleep", text=str(e))
        except Exception:
            log.exception("보관함을 열지 못함")
            opened.update(state="error", text="보관함을 열지 못했어요. 기록을 남겼어요")

    def reopen() -> None:
        opened.update(state="opening", text="", done=0.0)
        threading.Thread(target=opening, daemon=True).start()

    def saved_batches() -> None:
        """저장까지 마친(또는 저장됐는지 모르는) 묶음은 켤 때 스스로 이어 한다.

        백업, 대조, 삭제는 로컬 AI가 필요 없다. 저장 전의 묶음은 화면이 묻는다.
        함께 넣기가 묶음의 기록을 쓰기 전에 꺼졌으면 먼저 쓴다(together.restore).
        """
        c = opened["ctx"]
        if c is not None:
            try:
                together.restore(batch_tools(c, Job("잇기")))
            except Exception as e:  # noqa: BLE001 - 열기를 막지 않는다
                log.warning("함께 넣기를 잇지 못함: %s", type(e).__name__)
        for id in batch.pending(where.jobs_dir):
            try:
                state = batch.load(id, where.jobs_dir)
            except OSError, ValueError, TypeError:
                continue
            if state.step >= 4 or state.saving:
                # 다른 일이 돌고 있으면 다음에 켤 때 한다
                with contextlib.suppress(HTTPException):
                    resume_batch()
                return
        if together.pending(where.jobs_dir) and not batch.pending(where.jobs_dir):
            with contextlib.suppress(HTTPException):
                resume_batch()  # 남은 것이 mp3 바꾸기뿐이면 로컬 AI 없이 잇는다

    app.state.reopen = reopen
    app.state.job = lambda: jobs["job"]
    app.state.stop = stop
    app.state.context = lambda: opened["ctx"]

    @app.middleware("http")
    async def same_machine_only(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.headers.get("host", "") not in hosts:
            return JSONResponse({"detail": "다른 이름으로 들어온 요청"}, 421)
        if request.method not in _SAFE:
            origin = request.headers.get("origin")
            site = request.headers.get("sec-fetch-site", "same-origin")
            if (origin is not None and origin not in origins) or site not in (
                "same-origin",
                "none",
            ):
                return JSONResponse({"detail": "다른 곳에서 온 쓰기 요청"}, 403)
            kind = request.headers.get("content-type", "")
            if not kind.startswith("application/json"):
                return JSONResponse({"detail": "JSON으로 보내세요"}, 415)
        return await call_next(request)

    @app.exception_handler(Offline)
    async def offline(_request: Request, _exc: Offline) -> JSONResponse:
        opened.update(state="offline", text=OFFLINE)
        return JSONResponse({"detail": OFFLINE, "offline": True}, 503)

    def ctx() -> Context:
        found = opened["ctx"]
        if found is None:
            raise HTTPException(503, opened["text"] or WAKING)
        return found

    def guard[T](work: Callable[[], T]) -> T:
        try:
            return work()
        except Offline:
            raise
        except (Problem, LibraryProblem, edits.EditProblem, ObjectProblem) as e:
            raise HTTPException(400, str(e)) from e
        except FileNotFoundError as e:
            log.warning("파일 없음: %s", e)
            raise HTTPException(400, FILE_MISSING) from e
        except Exception as e:
            if is_offline(e):  # 풀의 연결이 끊긴 채였다
                raise Offline() from e
            raise

    # ── 상태
    measured: dict[str, float] = {"at": -1e9, "bytes": 0}

    def db_size(c: Context) -> int:
        """DB가 쓰는 양. 10분에 한 번만 잰다."""
        if time.monotonic() - measured["at"] > 600:
            measured.update(at=time.monotonic(), bytes=c.lib.db_bytes())
        return int(measured["bytes"])

    @app.get("/api/status")
    def status() -> dict[str, object]:
        out: dict[str, object] = {
            "state": opened["state"],
            "text": opened["text"],
            "done": opened["done"],
        }
        c = opened["ctx"]
        if c is None:
            return out

        def read() -> dict[str, object]:
            counts = c.lib.status()
            last = c.lib.last_change()
            return {
                **out,
                **counts,
                "review": len(_unsure(c)),
                "usage": c.usage(),
                "alerts": c.alerts,
                # 무료 한도(달마다 요청 5만 번)를 재려고 켠 뒤의 요청 수를 보인다
                "requests": {
                    "all": c.objects.requests,
                    "list": c.objects.list_requests,
                },
                "db": {"bytes": db_size(c), "warn": DB_WARN},
                "backup": c.backups.view(),
                "undo": None
                if last is None
                else {
                    "id": last["change_set_id"],
                    "kind": last["kind"],
                    "songs": last["songs"],
                },
                # 기다리는 함께 넣기(디스크가 빠짐 등)도 「계속」으로 잇는다
                "pending": batch.pending(where.jobs_dir)
                + together.pending(where.jobs_dir),
            }

        return guard(read)

    @app.post("/api/reopen")
    def again() -> dict[str, str]:
        """연결 안 됨이나 깨우기 실패 뒤에 다시 연다."""
        if opened["state"] in ("offline", "asleep", "error"):
            reopen()
        return {"state": opened["state"]}

    # ── 곡
    @app.get("/api/songs")
    def songs() -> list[dict[str, object]]:
        return guard(lambda: [_song(r) for r in ctx().lib.songs()])

    @app.get("/api/songs/{track_id}")
    def song(track_id: int) -> dict[str, object]:
        def read() -> dict[str, object]:
            r = ctx().lib.song(track_id)
            if r is None:
                raise HTTPException(404, "없는 노래예요")
            return {
                **_song(r),
                "lyrics": r["lyrics"] or "",
                "source": r["source"],
                "edits": [
                    {
                        "line": e["line_no"],
                        "before": e["before"],
                        "after": e["after"],
                        "applied": bool(e["applied"]),
                        "verdict": e["verdict"],
                    }
                    for e in ctx().lib.edits_of(track_id)
                ],
            }

        return guard(read)

    @app.get("/api/art/{album_id}")
    def art(album_id: int) -> Response:
        """앨범아트. 메모리에만 둔다."""

        def read() -> Response:
            c = ctx()
            found = c.art.get(album_id, lambda: c.lib.art(album_id))
            if found is None:
                raise HTTPException(404, "없는 앨범아트")
            data, mime = found
            return Response(data, media_type=mime, headers=NO_STORE)

        return guard(read)

    def _stream(track_id: int, request: Request, attach: bool) -> Response:
        c = ctx()
        r = c.lib.song(track_id)
        if r is None:
            raise HTTPException(404, "없는 노래예요")
        start = end = None
        if spec := request.headers.get("range"):
            m = _RANGE.match(spec.strip())
            if not m or (not m[1] and not m[2]):
                raise HTTPException(416, "범위가 맞지 않아요")
            if m[1]:
                start, end = int(m[1]), int(m[2]) if m[2] else None
            else:  # 끝에서 n바이트
                size = int(r["mp3_bytes"])
                start, end = max(0, size - int(m[2])), None
        try:
            got = c.objects.ranged(str(r["mp3_key"]), start, end)
        except ObjectProblem as e:
            if "범위" in str(e):
                return Response(
                    status_code=416,
                    headers={"Content-Range": f"bytes */{r['mp3_bytes']}"},
                )
            raise
        headers = {
            **NO_STORE,
            "Accept-Ranges": "bytes",
            "Content-Length": str(got.length),
        }
        if got.status == 206:
            headers["Content-Range"] = f"bytes {got.start}-{got.end}/{got.size}"
        if attach:
            name = mp3.file_name(str(r["artist"]), str(r["title"]))
            from urllib.parse import quote

            headers["Content-Disposition"] = (
                f"attachment; filename*=UTF-8''{quote(name)}"
            )
        return StreamingResponse(
            got.body, status_code=got.status, media_type="audio/mpeg", headers=headers
        )

    @app.get("/api/play/{track_id}")
    def play(track_id: int, request: Request) -> Response:
        """완성본을 재생한다. 범위 요청을 그대로 넘긴다."""
        return guard(lambda: _stream(track_id, request, False))

    # ── 수정, 삭제, 되돌리기
    def _change(body: EditBody) -> Change:
        art = mime = None
        if body.art:
            try:
                art = base64.b64decode(body.art, validate=True)
            except binascii.Error as e:
                raise Problem("앨범아트를 읽지 못했어요") from e
            if art.startswith(b"\x89PNG\r\n\x1a\n"):
                mime = "image/png"
            elif art.startswith(b"\xff\xd8\xff"):
                mime = "image/jpeg"
            else:
                raise Problem("앨범아트가 JPEG나 PNG가 아니에요")
        ms = parse_length(body.length) if body.length else None
        return Change(
            title=body.title,
            artist=body.artist,
            album=body.album,
            art=art,
            art_mime=mime,
            duration_ms=ms,
            source=body.source,
            lyrics=body.lyrics,
        )

    def swap_view() -> dict[str, object] | None:
        path = swap["mp3"]
        if path is None:
            return None
        try:
            seconds, quality = mp3_seconds(path), mp3.quality(path)
            rate = resample.NOTE if resample.needs(path) else None
        except Exception:  # noqa: BLE001 - 읽지 못하는 파일은 이름만
            seconds, quality, rate = None, None, None
        return {"name": path.name, "seconds": seconds, "quality": quality, "rate": rate}

    @app.post("/api/edit/drop")
    def drop_to(body: DropTo) -> dict[str, object]:
        """수정 창이 열리고 닫힐 때. 열 때 지난번에 고른 mp3를 비운다."""
        app.state.drop_to_edit = body.edit
        swap["mp3"] = None
        return {"ok": True}

    @app.post("/api/edit/mp3/pick")
    def pick_mp3() -> dict[str, object] | None:
        if paths := choose_files("바꿀 mp3를 고르세요", ("mp3",)):
            swap["mp3"] = paths[0]
        return swap_view()

    @app.get("/api/edit/mp3")
    def chosen_mp3() -> dict[str, object] | None:
        return swap_view()

    @app.post("/api/edit/mp3/clear")
    def clear_mp3() -> dict[str, object]:
        swap["mp3"] = None
        return {"ok": True}

    @app.post("/api/edit")
    def edit(body: EditBody) -> dict[str, object]:
        """여러 곡을 고친다. mp3를 다시 만드는 일이라 일로 띄운다."""
        change = guard(lambda: _change(body))
        new_mp3 = swap["mp3"] if body.mp3 else None
        if body.mp3 and (new_mp3 is None or len(body.ids) != 1):
            raise HTTPException(400, "mp3는 한 곡씩, 파일을 고른 뒤 바꿔요")

        def run(job: Job) -> int:
            c = ctx()
            job.progress(0, "mp3 다시 만드는 중", 0, len(body.ids), "")
            edits.edit(
                c.lib,
                c.objects,
                body.ids,
                change,
                progress=lambda d, t: job.progress(0, "mp3 다시 만드는 중", d, t, ""),
                where=where,
                new_mp3=new_mp3,
                bucket=c.bucket if new_mp3 is not None else None,
            )
            if new_mp3 is not None:
                swap["mp3"] = None
            c.changed(art=change.art is not None or change.album is not None)
            n = len(body.ids)
            job.message = f"{n}곡을 수정했어요" if n > 1 else "수정했어요"
            return 0

        return start("수정", run)

    @app.post("/api/delete")
    def delete(body: Ids) -> dict[str, object]:
        def write() -> dict[str, object]:
            c = ctx()
            change_set = edits.delete(c.lib, body.ids, where)
            c.changed()
            return {"undo": change_set}

        return guard(write)

    @app.post("/api/undo")
    def undo_one(body: UndoBody) -> dict[str, object]:
        """화면이 보낸 번호를 되돌린다. 이미 되돌린 번호면 아무것도 하지 않는다."""

        def write() -> dict[str, object]:
            c = ctx()
            done = edits.undo(c.lib, c.objects, body.id, where)
            if not done.already:
                c.changed(art=True)
            return {
                "kind": done.kind,
                "songs": len(done.tracks),
                "already": done.already,
            }

        return guard(write)

    # ── 플레이리스트
    @app.get("/api/playlists")
    def playlists() -> list[dict[str, object]]:
        return guard(
            lambda: [
                {"id": p["playlist_id"], "name": p["name"], "tracks": p["tracks"]}
                for p in ctx().lib.playlists()
            ]
        )

    @app.post("/api/playlists")
    def new_playlist(body: Name) -> dict[str, object]:
        def write() -> dict[str, object]:
            c = ctx()
            made = c.lib.new_playlist(body.name.strip())
            c.changed()
            return {"id": made}

        return guard(write)

    @app.post("/api/playlists/{playlist_id}/name")
    def rename(playlist_id: int, body: Name) -> dict[str, bool]:
        def write() -> dict[str, bool]:
            c = ctx()
            c.lib.rename_playlist(playlist_id, body.name.strip())
            c.changed()
            return {"ok": True}

        return guard(write)

    @app.post("/api/playlists/{playlist_id}/delete")
    def drop(playlist_id: int) -> dict[str, bool]:
        def write() -> dict[str, bool]:
            c = ctx()
            c.lib.drop_playlist(playlist_id)
            c.changed()
            return {"ok": True}

        return guard(write)

    @app.post("/api/playlists/{playlist_id}/tracks")
    def order(playlist_id: int, body: Order) -> dict[str, bool]:
        def write() -> dict[str, bool]:
            c = ctx()
            c.lib.set_playlist(playlist_id, body.ids)
            c.changed()
            return {"ok": True}

        return guard(write)

    # ── 확인 필요(판정자가 모른다고 한 고침)
    @app.get("/api/review")
    def review() -> list[dict[str, object]]:
        return guard(lambda: _unsure(ctx()))

    @app.post("/api/review")
    def answer(body: Verdict) -> dict[str, object]:
        """맞아요는 판정만 적는다.

        원래대로는 그 곡 가사를 되돌리고 mp3를 다시 만든다.
        """
        pairs = golden.read()
        pairs.append(golden.Pair(body.before, body.after, body.right))
        golden.write(pairs)
        if body.right:

            def mark() -> dict[str, object]:
                ctx().lib.set_verdict(
                    body.track_id, body.line, body.before, body.after, "맞음"
                )
                ctx().changed()
                return {"command": None}

            return guard(mark)

        def run(job: Job) -> int:
            c = ctx()
            row = c.lib.song(body.track_id)
            if row is None:
                raise edits.EditProblem("없는 노래예요")
            lines: list[str] = str(row["lyrics"] or "").split("\n")
            no = body.line
            old = (
                undo(lines[no - 1], body.before, body.after)
                if no <= len(lines)
                else None
            )
            if old is None:
                raise edits.EditProblem("고친 자리를 찾지 못했어요")
            lines[no - 1] = space(old, c.lib.keep_words())
            rows = [
                EditRow(
                    e["line_no"],
                    e["before"],
                    e["after"],
                    False
                    if (e["line_no"], e["before"], e["after"])
                    == (no, body.before, body.after)
                    else bool(e["applied"]),
                    "틀림"
                    if (e["line_no"], e["before"], e["after"])
                    == (no, body.before, body.after)
                    else e["verdict"],
                )
                for e in c.lib.edits_of(body.track_id)
            ]
            job.progress(0, "mp3 다시 만드는 중", 0, 1, "")
            edits.edit(
                c.lib,
                c.objects,
                [body.track_id],
                Change(lyrics="\n".join(lines)),
                {body.track_id: rows},
                where=where,
            )
            c.changed()
            job.message = "원래대로 돌렸어요"
            return 0

        return start("원래대로", run)

    # ── 노래 추가
    shelf: dict[str, Any] = {"gen": -1, "shelf": None}
    ears = classify.Ears(lambda: _listen_folder(where))

    def the_shelf(c: Context) -> classify.Shelf:
        """보관함의 모습. 보관함이 바뀌었을 때만 다시 읽는다(별칭 표도 한 번에)."""
        if shelf["gen"] != c.generation or shelf["shelf"] is None:
            shelf["shelf"] = classify.Shelf.read(c.lib.songs(), c.lib.aliases())
            shelf["gen"] = c.generation
        return shelf["shelf"]

    def sorted_plan() -> tuple[Plan, classify.Sorted | None]:
        p = basket.plan()
        c = opened["ctx"]
        if c is None:
            return p, None
        answers = classify.Answers(basket.picks, basket.kept)
        return p, classify.sort(p, the_shelf(c), answers, ears, hints.get)

    def plan() -> dict[str, object]:
        p, done = sorted_plan()
        c = opened["ctx"]
        if done is None or c is None:
            return view(p, basket.version)
        out = view(p, basket.version + hints.ticks + c.generation)
        unused = done.unused
        out["files"] = [
            {"id": f.id, "name": f.name, "kind": f.kind, "unused": f.id in unused}
            for f in p.files
        ]
        out["songs"] = [r.view() for r in done.rows]
        out["counts"] = done.counts()
        out["summary"] = classify.counted(done.rows)
        out["open"] = done.open
        out["ready"] = done.ready
        out["checking"] = hints.progress(done.waiting)
        out["unchecked"] = done.unchecked  # 「확인하지 못한 가수 N명」
        return out

    @app.get("/api/ingest")
    def show_plan() -> dict[str, object]:
        return guard(plan)

    @app.post("/api/ingest/pick")
    def pick(body: Pick) -> dict[str, object]:
        prompt, kinds = _KINDS[body.kind]
        if paths := choose_files(prompt, kinds):
            text = body.kind if body.kind in ("list", "lyrics") else None
            basket.add_paths(paths, text)
        return guard(plan)

    @app.post("/api/ingest/hint")
    def hint(body: Hint) -> dict[str, object]:
        """창에 놓은 txt가 떨어진 칸. 곡 정보 칸이면 목록, 가사 칸이면 가사다."""
        if body.kind in ("list", "lyrics"):
            basket.hint(body.kind, body.names)
        return guard(plan)

    @app.post("/api/ingest/empty")
    def empty(body: Pick) -> dict[str, object]:
        """한 칸을 비운다."""
        for f in [f for f in basket.files if f.kind == body.kind]:
            basket.remove_file(f.id)
        return guard(plan)

    @app.post("/api/ingest/paste")
    def paste(body: Paste) -> dict[str, object]:
        basket.paste(body.kind, body.text)
        return guard(plan)

    @app.post("/api/ingest/one")
    def one(body: Line) -> dict[str, object]:
        def write() -> dict[str, object]:
            basket.one(body.entry(), body.lyrics)
            return plan()

        return guard(write)

    @app.post("/api/ingest/assign")
    def assign(body: Assign) -> dict[str, object]:
        def write() -> dict[str, object]:
            basket.assign(body.file, body.song)
            return plan()

        return guard(write)

    @app.post("/api/ingest/answer")
    def decide(body: Answer) -> dict[str, object]:
        basket.answer(body.id, body.value)
        return guard(plan)

    @app.post("/api/ingest/recheck")
    def recheck() -> dict[str, object]:
        """확인하지 못한 가수를 MusicBrainz에 다시 묻는다(「다시 확인」)."""
        hints.again()
        return guard(plan)

    @app.post("/api/ingest/keep")
    def keep(body: Keep) -> dict[str, object]:
        basket.keep(body.id, body.keep)
        return guard(plan)

    @app.post("/api/ingest/remove")
    def remove(body: SongKey) -> dict[str, object]:
        basket.remove(body.song)
        return guard(plan)

    @app.post("/api/ingest/remove-file")
    def remove_file(body: FileId) -> dict[str, object]:
        basket.remove_file(body.file)
        return guard(plan)

    @app.post("/api/ingest/clear")
    def clear() -> dict[str, object]:
        basket.clear()
        return guard(plan)

    def batch_tools(c: Context, job: Job) -> batch.Tools:
        if tools is not None:
            given = tools(c, job)
            given.jobs_dir, given.work_dir = where.jobs_dir, where.work_dir
            return given
        from .gemma import JUDGE, MODEL, ask_gemma, ask_judge

        def progress(step: int, stage: str, done: int, total: int, text: str) -> None:
            if stop.is_set() and step == 3:
                raise KeyboardInterrupt  # 곡과 곡 사이에서 멈춘다. 다시 하면 이어 한다
            job.progress(step, stage, done, total, text)

        return batch.Tools(
            c.lib,
            c.objects,
            c.bucket,
            ask_gemma(),
            ask_judge(),
            made_label(f"{MODEL} {JUDGE}"),
            progress,
            jobs_dir=where.jobs_dir,
            work_dir=where.work_dir,
        )

    def _serving() -> Any:
        if tools is not None:
            from contextlib import nullcontext

            return nullcontext()
        from .gemma import serving

        return serving()

    def _finish(job: Job, record: together.Record) -> int:
        job.left = record.left
        job.message, job.parts = together.summary(record)
        job.problems = together.problems(record)
        basket.clear()
        ctx().changed(art=True)
        return 0 if all(part["ok"] for part in job.parts) else 1

    def _swapping(job: Job) -> Callable[[int, int, str], None]:
        def say(done: int, total: int, text: str) -> None:
            job.progress(0, "mp3 바꾸는 중", done, total, text)

        return say

    @app.post("/api/batch")
    def add() -> dict[str, object]:
        """새 곡은 일곱 단계로 넣고, mp3 바꾸기는 따로 저장한다(ADR-0015)."""
        the_plan, done = guard(sorted_plan)
        if done is None:
            raise HTTPException(503, WAKING)
        if not done.ready:
            raise HTTPException(
                400, "정할 것이나 맞지 않는 곡이 있어요. 아직 추가하지 않았어요"
            )
        new = classify.batch_plan(the_plan, done)
        kept = [Path(f.path) for f in done.left if f.path]

        def run(job: Job) -> int:
            c = ctx()
            tools = batch_tools(c, job)
            serving = _serving() if new.songs else contextlib.nullcontext()
            with serving:
                record = together.run(
                    new, done.swaps, tools, done.aliases, kept, _swapping(job)
                )
            return _finish(job, record)

        return start("노래 추가", run)

    @app.post("/api/batch/resume")
    def resume() -> dict[str, object]:
        """끝나지 않은 묶음을 이어 한다."""
        return resume_batch()

    def resume_batch() -> dict[str, object]:
        waiting = batch.pending(where.jobs_dir)
        groups = together.pending(where.jobs_dir)
        if not waiting and not groups:
            raise HTTPException(400, "계속할 노래 추가가 없어요")

        def run(job: Job) -> int:
            c = ctx()
            tools = batch_tools(c, job)
            state: batch.State | None = None
            if waiting:
                with _serving():
                    state = batch.resume(waiting[0], tools)
            records = [together.resume(g, tools, _swapping(job)) for g in groups]
            if records:
                return _finish(job, records[-1])
            assert state is not None
            job.left = state.left
            job.message = f"{len(state.track_ids)}곡을 추가했어요"
            basket.clear()
            c.changed()
            return 0

        return start("노래 추가", run)

    @app.post("/api/batch/abandon")
    def abandon() -> dict[str, object]:
        """저장하기 전에 멈춘 묶음을 치운다."""

        def write() -> dict[str, object]:
            c = ctx()
            for id in batch.pending(where.jobs_dir):
                batch.abandon(id, batch_tools(c, Job("치우기")))
            if together.pending(where.jobs_dir):  # 남은 mp3 바꾸기를 잇는다
                with contextlib.suppress(HTTPException):
                    resume_batch()
            return {"pending": batch.pending(where.jobs_dir)}

        try:
            return guard(write)
        except batch.BatchProblem as e:
            raise HTTPException(400, str(e)) from e

    # ── 다운로드
    @app.post("/api/download")
    def download(body: Folder) -> dict[str, object]:
        """폴더를 골라 완성본을 받는다. 같은 이름이 있으면 번호를 붙인다."""
        folder = choose_folder("mp3를 받을 폴더를 고르세요")
        if folder is None:
            return {"command": None}

        def run(job: Job) -> int:
            c = ctx()
            rows = c.lib.songs()
            wanted = set(body.ids)
            rows = [r for r in rows if body.all or r["track_id"] in wanted]
            for i, r in enumerate(rows, 1):
                job.progress(0, "다운로드 중", i - 1, len(rows), str(r["title"]))
                name = mp3.file_name(str(r["artist"]), str(r["title"]))
                target = Path(folder) / name
                n = 2
                while target.exists():
                    target = Path(folder) / f"{Path(name).stem} ({n}).mp3"
                    n += 1
                c.objects.download(str(r["mp3_key"]), target)
            job.message = f"{len(rows)}곡을 받았어요"
            return 0

        return start("다운로드", run)

    # ── 일
    def start(name: str, command: Callable[[Job], int]) -> dict[str, object]:
        with lock:
            now = jobs["job"]
            if now is not None and now.code is None:
                raise HTTPException(409, f"{now.command}이 아직 돌고 있어요")
            stop.clear()
            job = jobs["job"] = Job(name)

        def work() -> None:
            try:
                job.code = command(job)
            except KeyboardInterrupt:
                job.message = "일시정지했어요. 계속을 누르면 멈춘 곳부터 해요"
                job.code = 1
            except batch.BatchProblem as e:
                job.message = str(e)
                job.problems = e.problems
                job.step = e.step
                job.code = 1
            except (Problem, LibraryProblem, edits.EditProblem, ObjectProblem) as e:
                job.message = str(e)
                job.code = 1
            except Offline:
                job.message = OFFLINE
                job.code = 1
            except FileNotFoundError:
                log.exception("파일 없음")
                job.message = FILE_MISSING
                job.code = 1
            except Exception as e:
                if is_offline(e):
                    log.warning("%s 중 인터넷이 끊김", name)
                    job.message = OFFLINE
                else:
                    log.exception("%s 중 예상하지 못한 오류", name)
                    job.message = UNEXPECTED
                job.code = 1

        threading.Thread(target=work, daemon=True).start()
        return {"command": name}

    @app.post("/api/jobs/stop")
    def stop_job() -> dict[str, bool]:
        job = jobs["job"]
        running = job is not None and job.code is None
        if running:
            stop.set()
        return {"stopping": running}

    @app.get("/api/jobs/current")
    def current() -> dict[str, object] | None:
        job = jobs["job"]
        return None if job is None else job.view()

    # ── 앱 창
    @app.get("/api/app")
    def in_app() -> dict[str, object]:
        return {"app": window is not None}

    def need_window() -> Window:
        if window is None:
            raise HTTPException(404, "앱 창에서만 됩니다")
        return window

    @app.post("/api/app/quit")
    def quit_app(body: Quit) -> dict[str, str]:
        need_window().quit(body.when)
        return {"when": body.when}

    @app.post("/api/app/front")
    def to_front() -> dict[str, bool]:
        need_window().front()
        return {"ok": True}

    @app.get("/api/app/update")
    def new_version() -> dict[str, object]:
        return need_window().update()

    @app.post("/api/app/update")
    def install_version() -> dict[str, object]:
        return need_window().install()

    if SCREEN.is_dir():
        app.mount("/assets", StaticFiles(directory=SCREEN / "assets"), "assets")

        # 화면 폴더의 파일을 켤 때 한 번 센다. 주소로 받은 글자로 경로를 만들지 않는다
        files = (f for f in SCREEN.rglob("*") if f.is_file())
        served = {f.relative_to(SCREEN).as_posix(): f for f in files}

        @app.get("/{path:path}")
        def screen(path: str) -> FileResponse:
            return FileResponse(served.get(path) or SCREEN / "index.html")

    reopen()  # 맨 끝에서 연다. 여는 줄이 위의 일들을 부를 수 있다
    return app


def _unsure(c: Context) -> list[dict[str, object]]:
    """판정자가 모른다고 한 고침 가운데 아직 답하지 않은 것."""
    known = {(p.before, p.after) for p in golden.read()}
    out = []
    for r in c.lib.unsure():
        if (r["before"], r["after"]) in known:
            continue
        song = c.lib.song(int(r["track_id"]))
        lines = (song["lyrics"] if song else "").split("\n") if song else []
        no = int(r["line_no"])
        out.append(
            {
                "trackId": r["track_id"],
                "line": no,
                "before": r["before"],
                "after": r["after"],
                "text": lines[no - 1] if 0 < no <= len(lines) else "",
                "where": r["place"],
            }
        )
    return out


def open_real(say: Callable[[str, float], None]) -> Context:
    """키체인의 값으로 진짜 오라클, Object Storage, 허깅페이스에 붙는다."""
    from .backup import HfBucket
    from .library import Library
    from .objects import OciObjects
    from .oracle import Database

    database = Database()
    database.open(say)
    return Context(Library(database.connect), OciObjects(), HfBucket())


def serve(port: int = PORT) -> None:
    """같은 맥 안에서만 서버를 연다."""
    import uvicorn

    uvicorn.run(create_app(open_real, port), host=HOST, port=port, log_level="warning")


def _unused(_: Iterator[bytes]) -> None:  # pragma: no cover - 타입 검사용
    pass
