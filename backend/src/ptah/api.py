"""화면이 부르는 서버. 명령줄과 같은 함수를 부르고, 화면에만 있는 규칙은 두지 않는다.

같은 맥 안(127.0.0.1)에서만 받는다. 다른 웹 페이지가 브라우저를 시켜 보내는 쓰기 요청과
다른 이름(`Host`)으로 들어온 요청은 거부한다(DNS 다시 묶기 막기).
"""

import base64
import binascii
import os
import subprocess
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path

import psycopg
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import cli, db, golden
from .home import NoHome, find_home, folders, set_folders
from .inbox import Problem, mp3_length, one_song
from .mp3 import file_name
from .register import changes, save, unverified

HOST = "127.0.0.1"
PORT = int(os.environ.get("PTAH_PORT", "8433"))
# 개발 중에만 Vite 서버의 주소를 더한다. 예: http://localhost:5173
DEV_ORIGINS = [o for o in os.environ.get("PTAH_DEV_ORIGIN", "").split(",") if o]
SCREEN = Path(__file__).parents[3] / "frontend" / "dist"
_SAFE = {"GET", "HEAD", "OPTIONS"}


def _names(port: int) -> tuple[set[str], set[str]]:
    hosts = {f"{h}:{port}" for h in ("127.0.0.1", "localhost")}
    origins = {f"http://{h}" for h in hosts} | set(DEV_ORIGINS)
    return hosts | {h.removeprefix("http://") for h in DEV_ORIGINS}, origins


@dataclass
class Job:
    """오래 걸리는 명령 하나. 화면은 lines를 읽어 진행을 보여 준다."""

    command: str
    lines: list[str] = field(default_factory=list)
    code: int | None = None  # 끝나면 종료 코드

    def say(self, line: str) -> None:
        """명령이 내는 한 줄을 모은다."""
        self.lines.append(line)


class Folder(BaseModel):
    """가져올 곳과 완성할 곳."""

    raw: str
    done: str


class Choose(BaseModel):
    """맥의 폴더 창 제목."""

    prompt: str = "폴더를 고르세요"


class Numbers(BaseModel):
    """확인 도장을 찍을 곡 번호."""

    track_ids: list[int]


class Word(BaseModel):
    """앞으로 이 모양으로 둘 말."""

    word: str


class Answer(BaseModel):
    """골든셋 답 하나."""

    before: str
    after: str
    right: bool


class NewSong(BaseModel):
    """화면에서 넣는 한 곡. `노래.txt`의 한 줄과 같은 칸이다."""

    title: str
    artist: str
    album: str
    length: str  # 분:초
    source: str = "애플"
    lyrics: str
    art: str  # base64


def _line(s: NewSong) -> str:
    tail = "" if s.source == "애플" else f"////{s.source}"
    return f"{s.title}/{s.artist}//{s.album}///{s.length}{tail}"


def _choose_folder(prompt: str) -> str | None:
    """맥의 폴더 창을 띄운다. 웹 페이지는 고른 폴더의 전체 경로를 모른다(ADR-0004)."""
    script = f"POSIX path of (choose folder with prompt {_quote(prompt)})"
    done = subprocess.run(
        ["osascript", "-e", script], capture_output=True, text=True, check=False
    )
    if done.returncode:  # 취소를 누르면 오류로 끝난다
        return None
    return done.stdout.strip() or None


def _quote(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


# 화면에서 부르는 오래 걸리는 명령. 명령줄의 명령과 같은 함수다
_JOBS: dict[str, Callable[[cli.Say], int]] = {
    "add": lambda say: cli._add(None, True, say=say),
    "lyrics": lambda say: cli._lyrics(say=say),
    "mp3": lambda say: cli._mp3(say=say),
    "run": lambda say: cli._run(say=say),
}


def create_app(port: int = PORT) -> FastAPI:
    """서버를 만든다. 시험은 이것을 바로 부른다."""
    app = FastAPI(title="Ptah", docs_url=None, redoc_url=None, openapi_url=None)
    hosts, origins = _names(port)
    state: dict[str, Job | None] = {"job": None}
    lock = threading.Lock()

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
            # 폼으로는 JSON을 못 보낸다. 다른 페이지가 몰래 보내는 단순 요청을 막는다
            kind = request.headers.get("content-type", "")
            if not kind.startswith("application/json"):
                return JSONResponse({"detail": "JSON으로 보내세요"}, 415)
        return await call_next(request)

    def guard[T](work: Callable[[], T]) -> T:
        try:
            return work()
        except (NoHome, Problem, FileNotFoundError, db.DbProblem) as e:
            raise HTTPException(400, str(e)) from e

    def run_quick(command: Callable[[cli.Say], int]) -> dict[str, object]:
        job = Job("")
        code = guard(lambda: command(job.say))
        return {"code": code, "lines": job.lines}

    @app.get("/api/status")
    def status() -> dict[str, object]:
        def read() -> dict[str, object]:
            with db.connect() as conn:
                row = conn.execute(
                    "SELECT count(*), count(*) FILTER (WHERE verified_at IS NULL),"
                    " count(*) FILTER (WHERE lyrics_made IS NULL) FROM track"
                ).fetchone()
            assert row is not None
            return {"songs": row[0], "unverified": row[1], "unpolished": row[2]}

        return guard(read)

    @app.get("/api/songs")
    def songs() -> list[dict[str, object]]:
        """곡 목록. 볼 것(도장 없음, 다듬지 못함, 판정 모름)이 위로 온다."""

        def read() -> list[dict[str, object]]:
            with db.connect() as conn:
                rows = conn.execute(_SONGS).fetchall()
            keys = ("id", "title", "artist", "album", "seconds", "source")
            keys += ("verified", "made", "edits", "unsure", "lyrics", "raw")
            return [dict(zip(keys, r, strict=True)) for r in rows]

        return guard(read)

    @app.get("/api/unverified")
    def waiting() -> list[dict[str, object]]:
        def read() -> list[dict[str, object]]:
            with db.connect() as conn:
                return [{"id": n, "line": line} for n, line in unverified(conn)]

        return guard(read)

    @app.get("/api/changes")
    def changed() -> list[dict[str, object]]:
        def read() -> list[dict[str, object]]:
            with db.connect() as conn:
                return [c.__dict__ for c in changes(conn)]

        return guard(read)

    @app.get("/api/songs/{track_id}/edits")
    def edits(track_id: int) -> list[dict[str, object]]:
        """한 곡에서 고친 곳. 되돌린 것(applied 거짓)도 함께 보인다."""

        def read() -> list[dict[str, object]]:
            with db.connect() as conn:
                rows = conn.execute(
                    "SELECT line_no, before, after, applied, verdict FROM lyrics_edit"
                    " WHERE track_id = %s ORDER BY line_no, before",
                    (track_id,),
                ).fetchall()
            keys = ("line", "before", "after", "applied", "verdict")
            return [dict(zip(keys, r, strict=True)) for r in rows]

        return guard(read)

    @app.get("/api/mp3")
    def length(artist: str, title: str) -> dict[str, object]:
        """한 곡 넣기 화면이 칸을 다 쓴 뒤 길이와 파일 이름을 미리 본다."""

        def read() -> dict[str, object]:
            seconds = mp3_length(folders(find_home()).raw, artist, title)
            return {"seconds": seconds, "file": file_name(artist, title)}

        return guard(read)

    @app.get("/api/label")
    def to_label(count: int = 20) -> list[dict[str, object]]:
        """아직 답하지 않은 바뀐 말. `ptah label`과 같은 순서다."""

        def read() -> list[dict[str, object]]:
            known = {(p.before, p.after) for p in golden.read()}
            with db.connect() as conn:
                todo = [c for c in changes(conn) if (c.before, c.after) not in known]
            return [c.__dict__ for c in todo[:count]]

        return guard(read)

    @app.post("/api/label")
    def label(body: Answer) -> dict[str, int]:
        pairs = golden.read()
        pairs.append(golden.Pair(body.before, body.after, body.right))
        golden.write(pairs)
        return {"total": len(golden.read())}

    @app.get("/api/folders")
    def where() -> dict[str, str]:
        def read() -> dict[str, str]:
            f = folders(find_home())
            return {"raw": str(f.raw), "done": str(f.done)}

        return guard(read)

    @app.post("/api/folders")
    def move(body: Folder) -> dict[str, str]:
        def write() -> dict[str, str]:
            f = set_folders(find_home(), Path(body.raw), Path(body.done))
            return {"raw": str(f.raw), "done": str(f.done)}

        return guard(write)

    @app.post("/api/choose-folder")
    def choose(body: Choose) -> dict[str, str | None]:
        return {"path": _choose_folder(body.prompt)}

    @app.post("/api/verify")
    def stamp(body: Numbers) -> dict[str, object]:
        return run_quick(lambda say: cli._verify(body.track_ids, say=say))

    @app.post("/api/keep")
    def keep(body: Word) -> dict[str, object]:
        """되돌리기. 그 말을 지키고, 다시 다듬고, mp3를 다시 쓴다."""

        def undo(say: cli.Say) -> int:
            for step in (
                lambda: cli._keep(body.word, say=say),
                lambda: cli._lyrics(say=say),
                lambda: cli._mp3(say=say),
            ):
                if code := step():
                    return code
            return 0

        return start("undo", undo)

    @app.post("/api/songs")
    def add_one(body: NewSong) -> dict[str, object]:
        """한 곡 넣기. 폴더로 넣는 곡과 같은 함수로 읽고 저장한다."""

        def write() -> dict[str, object]:
            try:
                art = base64.b64decode(body.art, validate=True)
            except binascii.Error as e:
                raise Problem("앨범아트를 읽지 못했습니다") from e
            home = find_home()
            song = one_song(folders(home).raw, _line(body), body.lyrics, art)
            with db.connect() as conn:
                try:
                    did = save(conn, song)
                except psycopg.errors.IntegrityError as e:
                    why = e.diag.constraint_name or e
                    raise Problem(f"DB가 거부했습니다. {why}") from e
            backup = db.backup(home).name if did != "그대로" else None
            return {"did": did, "backup": backup}

        return guard(write)

    def start(name: str, command: Callable[[cli.Say], int]) -> dict[str, object]:
        with lock:
            now = state["job"]
            if now is not None and now.code is None:
                raise HTTPException(409, f"{now.command}이 아직 돌고 있습니다")
            job = state["job"] = Job(name)

        def work() -> None:
            try:
                job.code = command(job.say)
            except (NoHome, Problem, FileNotFoundError, db.DbProblem) as e:
                job.say(f"✕ {e}")
                job.code = 1
            except Exception as e:  # 화면이 끝을 알 수 있게 남긴다
                job.say(f"✕ 예상하지 못한 오류: {e!r}")
                job.code = 1
                raise

        threading.Thread(target=work, daemon=True).start()
        return {"command": name}

    @app.post("/api/jobs/{name}")
    def begin(name: str) -> dict[str, object]:
        if name not in _JOBS:
            raise HTTPException(404, f"없는 명령: {name}")
        return start(name, _JOBS[name])

    @app.get("/api/jobs/current")
    def current() -> dict[str, object] | None:
        job = state["job"]
        return None if job is None else job.__dict__

    if SCREEN.is_dir():
        app.mount("/assets", StaticFiles(directory=SCREEN / "assets"), "assets")

        @app.get("/{path:path}")
        def screen(path: str) -> FileResponse:
            return FileResponse(SCREEN / "index.html")

    return app


_SONGS = """
SELECT t.track_id, t.title, t.artist, a.title, t.duration_ms / 1000, t.source,
       t.verified_at IS NOT NULL, t.lyrics_made IS NOT NULL,
       count(e.*) FILTER (WHERE e.applied),
       count(e.*) FILTER (WHERE e.applied AND e.verdict = '모름'),
       t.lyrics, t.lyrics_raw
FROM track t JOIN album a USING (album_id)
LEFT JOIN lyrics_edit e USING (track_id)
GROUP BY t.track_id, a.title
ORDER BY (t.verified_at IS NULL OR t.lyrics_made IS NULL
          OR count(e.*) FILTER (WHERE e.applied AND e.verdict = '모름') > 0) DESC,
         t.track_id
"""


def serve(port: int = PORT) -> None:
    """같은 맥 안에서만 서버를 연다."""
    import uvicorn

    uvicorn.run(create_app(port), host=HOST, port=port, log_level="warning")
