"""화면이 부르는 서버. 명령줄과 같은 함수를 부르고, 화면에만 있는 규칙은 두지 않는다.

같은 맥 안(127.0.0.1)에서만 받는다. 다른 웹 페이지가 브라우저를 시켜 보내는 쓰기 요청과
다른 이름(`Host`)으로 들어온 요청은 거부한다(DNS 다시 묶기 막기).
"""

import base64
import binascii
import logging
import os
import re
import sqlite3
import subprocess
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import cli, db, golden
from .gemma import JUDGE, MODEL
from .home import NoHome, find_home, folders, set_folders
from .inbox import Problem, mp3_length, one_song, put_mp3
from .mp3 import file_name
from .register import changes, keep_word, polish_left, save, unverified, update

HOST = "127.0.0.1"
PORT = int(os.environ.get("PTAH_PORT", "8433"))
# 개발 중에만 Vite 서버의 주소를 더한다. 예: http://localhost:5173
DEV_ORIGINS = [o for o in os.environ.get("PTAH_DEV_ORIGIN", "").split(",") if o]
# 만든 화면. 앱은 묶음 안의 화면을 PTAH_SCREEN으로 준다
log = logging.getLogger("ptah.api")
# 화면에 보이는 말. 예외의 원문은 보내지 않고 기록(~/Library/Logs/Ptah)에만 남긴다
FILE_MISSING = (
    "고른 파일을 찾지 못했어요. 파일이 그 자리에 있는지 보고 다시 골라 주세요"
)
DB_REFUSED = "같은 곡이 이미 있거나 적은 값이 규칙에 맞지 않아 넣지 않았어요"
UNEXPECTED = (
    "예상하지 못한 문제로 멈췄어요. 기록을 남겼어요. "
    "다시 해 보고, 또 그러면 알려 주세요"
)
SCREEN = Path(
    os.environ.get("PTAH_SCREEN") or Path(__file__).parents[3] / "frontend" / "dist"
)
_SAFE = {"GET", "HEAD", "OPTIONS"}


def _names(port: int) -> tuple[set[str], set[str]]:
    hosts = {f"{h}:{port}" for h in ("127.0.0.1", "localhost")}
    origins = {f"http://{h}" for h in hosts} | set(DEV_ORIGINS)
    return hosts | {h.removeprefix("http://") for h in DEV_ORIGINS}, origins


# cli._lyrics의 줄: "✓ 3/98 가수 - 곡명", "✕ 3/98 가수 - 곡명: 이유",
# "2/7 맞음  전 → 후  (곡)"
_SONG_LINE = re.compile(r"[✓✕] (\d+)/(\d+) ")
_VERDICT_LINE = re.compile(r"(\d+)/(\d+) (?:맞음|틀림|모름) ")


@dataclass
class Job:
    """오래 걸리는 명령 하나. 화면은 단계와 몇 곡째인지만 사람 말로 보인다."""

    command: str
    lines: list[str] = field(
        default_factory=list
    )  # 명령의 원래 출력. 화면에 쏟지 않는다
    code: int | None = None  # 끝나면 종료 코드
    stage: str = ""  # add, lyrics, judge, mp3
    done: int = 0
    total: int | None = None
    problems: list[str] = field(default_factory=list)  # ✕로 시작한 줄

    def say(self, line: str) -> None:
        """명령이 내는 한 줄을 모으고 진행을 센다."""
        self.lines.append(line)
        song = _SONG_LINE.match(line) if self.stage == "lyrics" else None
        if line.startswith("✕ "):
            self.problems.append(line[song.end() if song else 2 :])
        if song:
            self.done, self.total = int(song[1]), int(song[2])
        verdict = _VERDICT_LINE.match(line)
        if verdict and self.stage in ("lyrics", "judge"):
            self.stage = "judge"
            self.done, self.total = int(verdict[1]), int(verdict[2])

    def begin(self, stage: str, total: int | None = None) -> None:
        """다음 단계로 넘어간다."""
        self.stage, self.done, self.total = stage, 0, total

    def view(self) -> dict[str, object]:
        """화면에 주는 모양. 원래 출력은 끝에 붙이지 않는다."""
        keys = ("command", "code", "stage", "done", "total", "problems")
        return {k: getattr(self, k) for k in keys}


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


class Answers(BaseModel):
    """확인 필요에서 모은 답. 원래대로(right 거짓)인 말은 앞으로 고치지 않는다."""

    answers: list[Answer]


class NewMp3(BaseModel):
    """화면에 놓은 mp3."""

    artist: str
    title: str
    data: str  # base64


class EditSong(BaseModel):
    """곡을 번호로 고친다. 그림과 mp3는 바꿀 때만 보낸다."""

    title: str
    artist: str
    album: str
    length: str  # 분:초
    lyrics: str  # 붙여 넣은 원본 가사
    art: str | None = None  # base64
    mp3: str | None = None  # base64


class NewSong(BaseModel):
    """화면에서 넣는 한 곡. `노래.txt`의 한 줄과 같은 칸이다."""

    title: str
    artist: str
    album: str
    length: str  # 분:초
    source: str = "애플"
    lyrics: str
    art: str  # base64


def _b64(text: str, what: str) -> bytes:
    try:
        return base64.b64decode(text, validate=True)
    except binascii.Error as e:
        raise Problem(f"{what}를 읽지 못했습니다") from e


def _ms(length: str) -> int:
    m, _, s = length.strip().partition(":")
    if not (m.isdigit() and s.isdigit() and len(s) == 2 and int(s) < 60):
        raise Problem("길이는 분:초로 적어 주세요. 예: 3:39")
    return (int(m) * 60 + int(s)) * 1000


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


def _polish_left() -> int:
    with db.connect() as conn:
        return polish_left(conn, f"{MODEL} {JUDGE}")


# 화면에서 부르는 오래 걸리는 명령의 단계. 명령줄의 명령과 같은 함수다
_STEPS: dict[str, Callable[[Job], int]] = {
    "add": lambda job: (job.begin("add"), cli._add(None, True, say=job.say))[1],
    "lyrics": lambda job: (
        job.begin("lyrics", _polish_left()),
        cli._lyrics(say=job.say),
    )[1],
    "mp3": lambda job: (job.begin("mp3"), cli._mp3(say=job.say))[1],
}
_JOBS: dict[str, tuple[str, ...]] = {
    "add": ("add",),
    "lyrics": ("lyrics",),
    "mp3": ("mp3",),
    "run": ("add", "lyrics", "mp3"),  # cli._run과 같은 순서
    "finish": ("lyrics", "mp3"),  # 확인 필요에서 도장을 찍은 뒤
}


class Window(Protocol):
    """맥 앱의 창. `ptah serve`로 브라우저에서 열 때는 없다."""

    def quit(self, when: str) -> None:
        """after: 하던 일이 끝나면 끈다. now: 지금 끈다. cancel: 끄지 않는다."""

    def front(self) -> None:
        """창을 앞으로 가져온다."""

    def update(self) -> dict[str, object]:
        """새 판이 있는지. 화면이 켜질 때 한 번 묻는다."""
        ...

    def install(self) -> dict[str, object]:
        """새 판으로 바꾼다. 사용자가 눌렀을 때만."""
        ...


class Quit(BaseModel):
    """창을 닫을 때 고른 것."""

    when: Literal["after", "now", "cancel"]


def create_app(port: int = PORT, window: Window | None = None) -> FastAPI:
    """서버를 만든다. 시험은 이것을 바로 부른다. 앱은 창을 함께 준다."""
    app = FastAPI(title="Ptah", docs_url=None, redoc_url=None, openapi_url=None)
    hosts, origins = _names(port)
    state: dict[str, Job | None] = {"job": None}
    lock = threading.Lock()
    app.state.job = lambda: state["job"]  # 앱이 창을 닫을 때 하던 일을 본다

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
        except (NoHome, Problem, db.DbProblem) as e:  # 우리가 쓴 말
            raise HTTPException(400, str(e)) from e
        except FileNotFoundError as e:
            log.warning("파일 없음: %s", e)
            raise HTTPException(400, FILE_MISSING) from e

    def run_quick(command: Callable[[cli.Say], int]) -> dict[str, object]:
        job = Job("")
        code = guard(lambda: command(job.say))
        return {"code": code, "lines": job.lines}

    @app.get("/api/status")
    def status() -> dict[str, object]:
        """보관함 위의 수와 확인 필요 수."""

        def read() -> dict[str, object]:
            with db.connect() as conn:
                row = conn.execute(_STATUS).fetchone()
                words = len(_unsure_words(conn))
            assert row is not None
            keys = ("songs", "albums", "artists", "seconds", "unverified", "unpolished")
            out: dict[str, object] = dict(zip(keys, row, strict=True))
            out["review"] = int(row[4]) + words
            return out

        return guard(read)

    @app.get("/api/songs")
    def songs() -> list[dict[str, object]]:
        """보관함의 곡. 가사는 곡을 열 때 따로 받는다."""

        def read() -> list[dict[str, object]]:
            with db.connect() as conn:
                rows = conn.execute(_SONGS).fetchall()
            keys = ("id", "title", "artist", "album", "seconds", "art")
            return [dict(zip(keys, r, strict=True)) for r in rows]

        return guard(read)

    @app.get("/api/songs/{track_id}")
    def song(track_id: int) -> dict[str, object]:
        def read() -> dict[str, object]:
            with db.connect() as conn:
                row = conn.execute(_SONG, (track_id,)).fetchone()
            if row is None:
                raise HTTPException(404, "없는 노래예요")
            keys = ("id", "title", "artist", "album", "seconds", "art")
            keys += ("lyrics", "raw", "verified")
            out: dict[str, object] = dict(zip(keys, row, strict=True))
            out["verified"] = bool(out["verified"])  # SQLite는 참거짓을 0과 1로 준다
            return out

        return guard(read)

    @app.get("/api/art/{album_id}")
    def art(album_id: int) -> Response:
        """앨범아트의 바이트를 그대로 준다. 주소에 지문이 있어 오래 저장해도 된다."""
        with db.connect() as conn:
            row = conn.execute(
                "SELECT art, art_mime FROM album WHERE album_id = ?", (album_id,)
            ).fetchone()
        if row is None:
            raise HTTPException(404, "없는 앨범아트")
        cache = {"Cache-Control": "public, max-age=31536000, immutable"}
        return Response(bytes(row[0]), media_type=row[1], headers=cache)

    @app.get("/api/review")
    def review() -> dict[str, object]:
        """확인 필요: 도장 없는 곡과, 판정이 모름인데 아직 답하지 않은 말."""

        def read() -> dict[str, object]:
            with db.connect() as conn:
                rows = conn.execute(_WAITING).fetchall()
                words = _unsure_words(conn)
            keys = ("id", "title", "artist", "album", "seconds", "art")
            return {
                "songs": [dict(zip(keys, r, strict=True)) for r in rows],
                "words": words,
            }

        return guard(read)

    @app.post("/api/review/words")
    def answer_words(body: Answers) -> dict[str, object]:
        """모아 둔 답을 한 번에 적는다. 원래대로가 있으면 다시 다듬기는 한 번만."""

        def write() -> None:
            pairs = golden.read()
            pairs += [golden.Pair(a.before, a.after, a.right) for a in body.answers]
            golden.write(pairs)

        wrong = [a.before for a in body.answers if not a.right]
        if not wrong:
            write()
            return {"command": None}

        def undo(job: Job) -> int:
            job.begin("keep")
            with db.connect() as conn:
                for word in wrong:
                    keep_word(conn, word)
            for step in ("lyrics", "mp3"):
                if code := _STEPS[step](job):
                    return code
            return 0

        # 차례를 잡지 못하면(409) 답을 적지 않는다. 화면이 답을 들고 있다가 다시 보낸다
        return start("undo", undo, first=write)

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
                    " WHERE track_id = ? ORDER BY line_no, before",
                    (track_id,),
                ).fetchall()
            keys = ("line", "before", "after", "applied", "verdict")
            out: list[dict[str, object]] = [
                dict(zip(keys, r, strict=True)) for r in rows
            ]
            for one in out:
                one["applied"] = bool(one["applied"])
            return out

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
                except sqlite3.IntegrityError as e:
                    log.warning("DB가 거부함: %s", e)
                    raise Problem(DB_REFUSED) from e
            backup = db.backup(home).name if did != "그대로" else None
            return {"did": did, "backup": backup}

        return guard(write)

    @app.post("/api/songs/{track_id}")
    def edit(track_id: int, body: EditSong) -> dict[str, object]:
        """곡을 번호로 고친다. 이름을 고쳐도 같은 곡이고 mp3는 처음 파일을 따라간다."""

        def write() -> dict[str, object]:
            home = find_home()
            root = folders(home).raw
            with db.connect() as conn:
                row = conn.execute(
                    "SELECT a.art FROM track t JOIN album a USING (album_id)"
                    " WHERE track_id = ?",
                    (track_id,),
                ).fetchone()
                if row is None:
                    raise Problem("없는 노래예요")
                picture = _b64(body.art, "앨범아트") if body.art else bytes(row[0])
                if body.mp3:
                    put_mp3(root, body.artist, body.title, _b64(body.mp3, "mp3"))
                did = update(
                    conn,
                    root,
                    track_id,
                    title=body.title,
                    artist=body.artist,
                    album=body.album,
                    duration_ms=_ms(body.length),
                    source=_source(conn, track_id),
                    lyrics_raw=body.lyrics,
                    art=picture,
                    new_mp3=bool(body.mp3),
                )
            backup = db.backup(home).name if did != "그대로" else None
            return {"did": did, "backup": backup}

        return guard(write)

    @app.post("/api/mp3")
    def drop_mp3(body: NewMp3) -> dict[str, object]:
        """놓은 mp3를 가져올 곳의 노래 폴더에 새로 둔다. 있던 파일은 덮지 않는다."""

        def write() -> dict[str, object]:
            root = folders(find_home()).raw
            saved = put_mp3(root, body.artist, body.title, _b64(body.data, "mp3"))
            return {
                "file": saved.name,
                "seconds": mp3_length(root, body.artist, body.title),
            }

        return guard(write)

    @app.post("/api/import")
    def import_folder(body: Choose) -> dict[str, object]:
        """폴더째 가져오기: 맥의 창으로 고른 폴더를 가져올 곳으로 두고 끝까지 돌린다."""
        path = _choose_folder(body.prompt)
        if path is None:
            return {"command": None}
        guard(lambda: set_folders(find_home(), Path(path), folders(find_home()).done))
        return begin("run")

    def start(
        name: str,
        command: Callable[[Job], int],
        first: Callable[[], None] | None = None,
    ) -> dict[str, object]:
        """차례를 잡은 뒤에만 `first`를 하고 일을 띄운다.

        차례가 없으면(409) `first`도 하지 않는다.
        """
        with lock:
            now = state["job"]
            if now is not None and now.code is None:
                raise HTTPException(409, f"{now.command}이 아직 돌고 있습니다")
            try:
                turn = guard(lambda: db.take_turn(f"화면의 {name}"))
            except db.Busy as e:  # 명령줄에서 돌고 있다
                raise HTTPException(409, str(e)) from None
            if first is not None:
                try:
                    guard(first)
                except BaseException:
                    turn.close()
                    raise
            job = state["job"] = Job(name)

        def work() -> None:
            try:
                job.code = command(job)
            except (NoHome, Problem, db.DbProblem) as e:  # 우리가 쓴 말
                job.say(f"✕ {e}")
                job.code = 1
            except FileNotFoundError:
                log.exception("파일 없음")
                job.say(f"✕ {FILE_MISSING}")
                job.code = 1
            except Exception:  # 화면이 끝을 알 수 있게 남긴다. 원문은 기록에만
                log.exception("%s 중 예상하지 못한 오류", name)
                job.say(f"✕ {UNEXPECTED}")
                job.code = 1
            finally:
                turn.close()

        threading.Thread(target=work, daemon=True).start()
        return {"command": name}

    @app.post("/api/jobs/{name}")
    def begin(name: str) -> dict[str, object]:
        if name not in _JOBS:
            raise HTTPException(404, f"없는 명령: {name}")

        def run(job: Job) -> int:
            codes = [_STEPS[step](job) for step in _JOBS[name]]
            return 1 if any(codes) else 0

        return start(name, run)

    @app.get("/api/jobs/current")
    def current() -> dict[str, object] | None:
        job = state["job"]
        return None if job is None else job.view()

    @app.get("/api/app")
    def in_app() -> dict[str, object]:
        """앱 창에서 열렸나. 브라우저에서는 닫기 물음과 새 판 알림을 보이지 않는다."""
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
        if (SCREEN / "brand").is_dir():  # 앱을 만들 때 받아 넣은 로고
            app.mount("/brand", StaticFiles(directory=SCREEN / "brand"), "brand")

        @app.get("/{path:path}")
        def screen(path: str) -> FileResponse:
            return FileResponse(SCREEN / "index.html")

    return app


_ART = "'/api/art/' || a.album_id || '?v=' || substr(lower(hex(a.art_sha256)), 1, 12)"

_STATUS = """
SELECT count(*), count(DISTINCT album_id), count(DISTINCT ptah_lower(artist)),
       coalesce(sum(duration_ms) / 1000, 0),
       count(*) FILTER (WHERE verified_at IS NULL),
       count(*) FILTER (WHERE lyrics_made IS NULL)
FROM track
"""

_SONGS = f"""
SELECT t.track_id, t.title, t.artist, a.title, t.duration_ms / 1000, {_ART}
FROM track t JOIN album a USING (album_id)
ORDER BY t.title, t.track_id  -- 글자 값 순서(BINARY)
"""

_SONG = f"""
SELECT t.track_id, t.title, t.artist, a.title, t.duration_ms / 1000, {_ART},
       t.lyrics, t.lyrics_raw, t.verified_at IS NOT NULL
FROM track t JOIN album a USING (album_id)
WHERE t.track_id = ?
"""

_WAITING = f"""
SELECT t.track_id, t.title, t.artist, a.title, t.duration_ms / 1000, {_ART}
FROM track t JOIN album a USING (album_id)
WHERE t.verified_at IS NULL ORDER BY t.track_id
"""

_UNSURE = """
SELECT e.before, e.after, t.lyrics, e.line_no, t.artist || ' · ' || t.title
FROM lyrics_edit e JOIN track t USING (track_id)
WHERE e.applied AND e.verdict = '모름'
ORDER BY t.track_id, e.line_no
"""


def _unsure_words(conn: db.Conn) -> list[dict[str, str]]:
    """판정자가 모른다고 한 말 가운데 골든셋에 답이 없는 것. 같은 짝은 한 번만."""
    known = {(p.before, p.after) for p in golden.read()}
    seen: dict[tuple[str, str], dict[str, str]] = {}
    for before, after, lyrics, no, where in conn.execute(_UNSURE).fetchall():
        lines = lyrics.split("\n")
        line = lines[no - 1] if 0 < no <= len(lines) else ""
        if (before, after) not in known and (before, after) not in seen:
            seen[before, after] = {
                "before": before,
                "after": after,
                "line": line,
                "where": where,
            }
    return list(seen.values())


def _source(conn: db.Conn, track_id: int) -> str:
    row = conn.execute(
        "SELECT source FROM track WHERE track_id = ?", (track_id,)
    ).fetchone()
    return row[0] if row else "애플"


def serve(port: int = PORT) -> None:
    """같은 맥 안에서만 서버를 연다."""
    import uvicorn

    uvicorn.run(create_app(port), host=HOST, port=port, log_level="warning")
