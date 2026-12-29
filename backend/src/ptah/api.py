"""화면이 부르는 서버. 명령줄과 같은 함수를 부르고, 화면에만 있는 규칙은 두지 않는다.

같은 맥 안(127.0.0.1)에서만 받는다. 다른 웹 페이지가 브라우저를 시켜 보내는 쓰기 요청과
다른 이름(`Host`)으로 들어온 요청은 거부한다(DNS 다시 묶기 막기).

원본은 Cloudflare에 있다(ADR-0011). 화면은 Cloudflare에 바로 붙지 않는다.
열쇠는 이 서버만 들고, 앨범아트도 이 서버가 받아 준다.
인터넷이 끊기면 503과 `{"offline": true}`를 준다.
"""

import logging
import os
import re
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

from . import cli, cloud, golden
from .cloud import CloudProblem, Offline, Over
from .export import existing, finished
from .gemma import JUDGE, MODEL
from .ingest import Basket, Entry, Problem, parse_length, view
from .register import changes, keep_word, polish_left, unverified, update, verify
from .turn import Busy, take_turn

HOST = "127.0.0.1"
PORT = int(os.environ.get("PTAH_PORT", "8433"))
# 개발 중에만 Vite 서버의 주소를 더한다. 예: http://localhost:5173
DEV_ORIGINS = [o for o in os.environ.get("PTAH_DEV_ORIGIN", "").split(",") if o]
log = logging.getLogger("ptah.api")
# 화면에 보이는 말. 예외의 원문은 보내지 않고 기록(~/Library/Logs/Ptah)에만 남긴다
FILE_MISSING = (
    "고른 파일을 찾지 못했어요. 파일이 그 자리에 있는지 보고 다시 골라 주세요"
)
UNEXPECTED = (
    "예상하지 못한 문제로 멈췄어요. 기록을 남겼어요. "
    "다시 해 보고, 또 그러면 알려 주세요"
)
# 만든 화면. 앱은 묶음 안의 화면을 PTAH_SCREEN으로 준다
SCREEN = Path(
    os.environ.get("PTAH_SCREEN") or Path(__file__).parents[3] / "frontend" / "dist"
)
_SAFE = {"GET", "HEAD", "OPTIONS"}
_COUNT = re.compile(r"^\d+/\d+ ")
_ART_MIMES = {"image/jpeg", "image/png"}


def _names(port: int) -> tuple[set[str], set[str]]:
    hosts = {f"{h}:{port}" for h in ("127.0.0.1", "localhost")}
    origins = {f"http://{h}" for h in hosts} | set(DEV_ORIGINS)
    return hosts | {h.removeprefix("http://") for h in DEV_ORIGINS}, origins


@dataclass
class Job:
    """오래 걸리는 일 하나. 화면은 단계, 지금 곡, 몇 곡째인지만 사람 말로 보인다."""

    command: str
    lines: list[str] = field(
        default_factory=list
    )  # 명령의 원래 출력. 화면에 쏟지 않는다
    code: int | None = None  # 끝나면 종료 코드
    stage: str = ""
    current: str = ""
    done: int = 0
    total: int | None = None
    problems: list[str] = field(default_factory=list)  # ✕로 시작한 줄
    over: bool = False  # 사용량 한도 때문에 멈췄다

    def say(self, line: str) -> None:
        """명령이 내는 한 줄을 모은다."""
        self.lines.append(line)
        if line.startswith("✕ "):  # 몇 번째 곡인지(12/98)는 진행 칸이 보인다
            self.problems.append(_COUNT.sub("", line[2:], count=1))

    def progress(self, current: str, done: int, total: int | None) -> None:
        """지금 곡과 몇 곡째인지."""
        self.current, self.done, self.total = current, done, total

    def begin(self, stage: str, total: int | None = None) -> None:
        """다음 단계로 넘어간다."""
        self.stage, self.current, self.done, self.total = stage, "", 0, total

    def view(self) -> dict[str, object]:
        """화면에 주는 모양(api.ts의 Job). 원래 출력은 붙이지 않는다."""
        keys = (
            "command",
            "code",
            "stage",
            "current",
            "done",
            "total",
            "problems",
            "over",
        )
        return {k: getattr(self, k) for k in keys}


class Numbers(BaseModel):
    """확인 도장을 찍을 곡 번호."""

    track_ids: list[int]


class Answer(BaseModel):
    """골든셋 답 하나."""

    before: str
    after: str
    right: bool


class Answers(BaseModel):
    """확인 필요에서 모은 답. 원래대로(right 거짓)인 말은 앞으로 고치지 않는다."""

    answers: list[Answer]


Source = Literal["애플", "벅스"]


class Line(BaseModel):
    """곡 한 줄의 네 칸과 출처."""

    title: str
    artist: str
    album: str
    length: str  # 분:초
    source: Source = "애플"

    def entry(self) -> Entry:
        """칸을 다듬어 Entry로. 빈칸이면 Problem."""
        title, artist, album = (
            v.strip() for v in (self.title, self.artist, self.album)
        )
        if not (title and artist and album):
            raise Problem("곡명, 가수, 앨범 중 빈칸이 있어요")
        return Entry(title, artist, album, parse_length(self.length), self.source)


class OneSong(Line):
    """한 곡 넣기."""

    lyrics: str = ""


class Fix(Line):
    """넣기 계획의 곡 한 줄을 고친다."""

    song: str


class Paste(BaseModel):
    """붙여 넣은 노래 목록이나 가사."""

    kind: Literal["list", "lyrics"]
    text: str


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


class EditSong(Line):
    """곡을 번호로 고친다. 새 그림이나 mp3는 서버가 파일 창을 열어 받는다."""

    lyrics: str  # 붙여 넣은 원본 가사
    newArt: bool = False  # noqa: N815 - 화면(api.ts)의 이름
    newMp3: bool = False  # noqa: N815


class Start(BaseModel):
    """일을 시작할 때 고른 것."""

    over: bool = False  # 사용량 한도를 넘겨도 된다


class Which(BaseModel):
    """내보낼 곡. all이 참이면 완성된 곡 전부."""

    all: bool = False
    ids: list[int] = []


class ExportStart(Which):
    """내보내기 시작."""

    folder: str
    overwrite: bool = False


def _osascript(script: str) -> str | None:
    done = subprocess.run(
        ["osascript", "-e", script], capture_output=True, text=True, check=False
    )
    if done.returncode:  # 취소를 누르면 오류로 끝난다
        return None
    return done.stdout.strip() or None


def choose_folder(prompt: str) -> str | None:
    """맥의 폴더 창을 띄운다. 웹 페이지는 고른 폴더의 전체 경로를 모른다(ADR-0004)."""
    return _osascript(f"POSIX path of (choose folder with prompt {_quote(prompt)})")


def choose_files(prompt: str, *, many: bool = True) -> list[Path]:
    """맥의 파일 창을 띄운다. 고르지 않으면 빈 목록."""
    multiple = " with multiple selections allowed" if many else ""
    script = (
        f"set picked to choose file with prompt {_quote(prompt)}{multiple}\n"
        "if class of picked is not list then set picked to {picked}\n"
        'set out to ""\n'
        "repeat with f in picked\n"
        "set out to out & POSIX path of f & linefeed\n"
        "end repeat\n"
        "out"
    )
    found = _osascript(script)
    return [Path(line) for line in found.splitlines() if line] if found else []


def _quote(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _polish_left() -> int:
    return polish_left(cloud.connect(), f"{MODEL} {JUDGE}")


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


def _song(r: dict[str, object]) -> dict[str, object]:
    return {
        "id": r["track_id"],
        "title": r["title"],
        "artist": r["artist"],
        "album": r["album"],
        "seconds": r["seconds"],
        # 앨범아트 주소. 파일 지문의 앞부분을 붙여 그림이 바뀌면 다시 받게 한다
        "art": f"/api/art/{r['album_id']}?v={str(r['art_key'])[:12]}",
        "done": bool(r.get("mp3_done", False)),
    }


def create_app(port: int = PORT, window: Window | None = None) -> FastAPI:
    """서버를 만든다. 시험은 이것을 바로 부른다. 앱은 창을 함께 준다."""
    app = FastAPI(title="Ptah", docs_url=None, redoc_url=None, openapi_url=None)
    hosts, origins = _names(port)
    state: dict[str, Job | None] = {"job": None}
    lock = threading.Lock()
    basket = Basket()
    app.state.job = lambda: state["job"]  # 앱이 창을 닫을 때 하던 일을 본다
    app.state.basket = basket  # 앱 창에 놓은 파일은 앱이 여기에 넣는다(app.py)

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

    @app.exception_handler(Offline)
    async def offline(_request: Request, _exc: Offline) -> JSONResponse:
        return JSONResponse({"detail": cloud.OFFLINE, "offline": True}, 503)

    def guard[T](work: Callable[[], T]) -> T:
        try:
            return work()
        except Offline:
            raise
        except (Problem, CloudProblem) as e:  # 우리가 쓴 말
            raise HTTPException(400, str(e)) from e
        except FileNotFoundError as e:
            log.warning("파일 없음: %s", e)
            raise HTTPException(400, FILE_MISSING) from e

    def store() -> cloud.Store:
        return cloud.connect()

    def run_quick(command: Callable[[cli.Say], int]) -> dict[str, object]:
        job = Job("")
        code = guard(lambda: command(job.say))
        return {"code": code, "lines": job.lines}

    @app.get("/api/status")
    def status() -> dict[str, object]:
        """보관함 위의 수, 확인 필요 수, R2 사용량."""

        def read() -> dict[str, object]:
            s = store()
            row = s.one("status")
            assert row is not None
            words = len(_unsure_words(s))
            out: dict[str, object] = dict(row)
            out["review"] = int(row["unverified"]) + words
            used = s.usage()
            out["usage"] = {k: used[k] for k in ("bytes", "warn", "block")}
            return out

        return guard(read)

    @app.get("/api/songs")
    def songs() -> list[dict[str, object]]:
        def read() -> list[dict[str, object]]:
            s = store()
            done = {r["track_id"] for r in s.rows("finished")}
            return [
                _song({**r, "mp3_done": r["track_id"] in done}) for r in s.rows("songs")
            ]

        return guard(read)

    @app.get("/api/songs/{track_id}")
    def song(track_id: int) -> dict[str, object]:
        def read() -> dict[str, object]:
            r = store().one("song", track_id=track_id)
            if r is None:
                raise HTTPException(404, "없는 노래예요")
            out = _song(r)
            out |= {
                "lyrics": r["lyrics"],
                "raw": r["lyrics_raw"],
                "verified": bool(r["verified"]),
                "source": r["source"],
            }
            return out

        return guard(read)

    @app.get("/api/art/{album_id}")
    def art(album_id: int) -> Response:
        """앨범아트. 화면은 R2에 바로 붙지 않고 여기서 받는다."""

        def read() -> Response:
            s = store()
            row = s.one("album_art", album_id=album_id)
            if row is None or row["mime"] not in _ART_MIMES:
                raise HTTPException(404, "없는 앨범아트")
            cache = {"Cache-Control": "private, max-age=31536000, immutable"}
            return Response(
                s.get(row["art_key"]), media_type=row["mime"], headers=cache
            )

        return guard(read)

    @app.get("/api/review")
    def review() -> dict[str, object]:
        """확인 필요: 도장 없는 곡과, 판정이 모름인데 아직 답하지 않은 말."""

        def read() -> dict[str, object]:
            s = store()
            return {
                "songs": [_song(r) for r in s.rows("unverified")],
                "words": _unsure_words(s),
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
            job.begin("말 고치기")
            s = store()
            for word in wrong:
                keep_word(s, word)
            for name in ("lyrics", "mp3"):
                if code := _STEPS[name](job, False):
                    return code
            return 0

        # 차례를 잡지 못하면(409) 답을 적지 않는다. 화면이 답을 들고 있다가 다시 보낸다
        return start("words", undo, first=write)

    @app.get("/api/unverified")
    def waiting() -> list[dict[str, object]]:
        return guard(
            lambda: [{"id": n, "line": line} for n, line in unverified(store())]
        )

    @app.get("/api/changes")
    def changed() -> list[dict[str, object]]:
        return guard(lambda: [c.__dict__ for c in changes(store())])

    @app.get("/api/songs/{track_id}/edits")
    def edits(track_id: int) -> list[dict[str, object]]:
        """한 곡에서 고친 곳. 되돌린 것(applied 거짓)도 함께 보인다."""

        def read() -> list[dict[str, object]]:
            return [
                {
                    "line": r["line_no"],
                    "before": r["before"],
                    "after": r["after"],
                    "applied": bool(r["applied"]),
                    "verdict": r["verdict"],
                }
                for r in store().rows("edits_of", track_id=track_id)
            ]

        return guard(read)

    @app.get("/api/label")
    def to_label(count: int = 20) -> list[dict[str, object]]:
        """아직 답하지 않은 바뀐 말. `ptah label`과 같은 순서다."""

        def read() -> list[dict[str, object]]:
            known = {(p.before, p.after) for p in golden.read()}
            todo = [c for c in changes(store()) if (c.before, c.after) not in known]
            return [c.__dict__ for c in todo[:count]]

        return guard(read)

    @app.post("/api/label")
    def label(body: Answer) -> dict[str, int]:
        pairs = golden.read()
        pairs.append(golden.Pair(body.before, body.after, body.right))
        golden.write(pairs)
        return {"total": len(golden.read())}

    @app.post("/api/verify")
    def stamp(body: Numbers) -> dict[str, object]:
        def stamp_ids(say: cli.Say) -> int:
            if verify(cloud.connect(), body.track_ids):
                say("✕ 없는 곡이 있어 아무것도 찍지 않았어요")
                return 1
            say(f"✓ 확인 {len(set(body.track_ids))}")
            return 0

        return run_quick(stamp_ids)

    @app.post("/api/songs/{track_id}")
    def edit(track_id: int, body: EditSong) -> dict[str, object]:
        """곡을 번호로 고친다. 이름을 고쳐도 같은 곡이다.

        이름을 고치면 확인 도장이 지워진다.
        """

        def write() -> dict[str, object]:
            e = body.entry()
            picture = mp3 = None
            if body.newArt:
                found = choose_files("새 앨범아트를 고르세요", many=False)
                if not found:
                    return {"did": "그대로"}
                picture = found[0]
            if body.newMp3:
                found = choose_files("새 mp3를 고르세요", many=False)
                if not found:
                    return {"did": "그대로"}
                mp3 = found[0]
            turn = take_turn("화면의 고치기")
            try:
                did = update(
                    store(),
                    track_id,
                    title=e.title,
                    artist=e.artist,
                    album=e.album,
                    duration_ms=e.duration_ms,
                    source=e.source,
                    lyrics_raw=body.lyrics,
                    art=picture,
                    new_mp3=mp3,
                )
            finally:
                turn.close()
            return {"did": did}

        try:
            return guard(write)
        except Busy as e:
            raise HTTPException(409, str(e)) from None

    # ── 노래 넣기

    def plan() -> dict[str, object]:
        try:
            known = cli.known(store())
        except Offline:
            raise
        return view(basket.plan(known), basket.version)

    @app.get("/api/ingest")
    def show_plan() -> dict[str, object]:
        return guard(plan)

    @app.post("/api/ingest/choose")
    def choose_ingest() -> dict[str, object]:
        paths = choose_files("넣을 파일을 고르세요(노래 목록, 가사, mp3, 앨범아트)")
        if paths:
            basket.add_paths(paths)
        return guard(plan)

    @app.post("/api/ingest/paste")
    def paste(body: Paste) -> dict[str, object]:
        basket.paste(body.kind, body.text)
        return guard(plan)

    @app.post("/api/ingest/one")
    def one(body: OneSong) -> dict[str, object]:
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

    @app.post("/api/ingest/fix")
    def fix(body: Fix) -> dict[str, object]:
        def write() -> dict[str, object]:
            basket.fix(body.song, body.entry())
            return plan()

        return guard(write)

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

    # ── 내보내기

    @app.post("/api/export/check")
    def export_check(body: Which) -> dict[str, object]:
        """폴더를 고르고, 이미 있는 파일 이름을 알려 준다. 덮어쓸지는 화면이 묻는다."""

        def read() -> dict[str, object]:
            folder = choose_folder("mp3를 내보낼 폴더를 고르세요")
            if folder is None:
                return {"folder": None, "songs": 0, "existing": []}
            items = finished(store(), None if body.all else body.ids)
            return {
                "folder": folder,
                "songs": len(items),
                "existing": existing(items, Path(folder)),
            }

        return guard(read)

    @app.post("/api/jobs/export")
    def export_start(body: ExportStart) -> dict[str, object]:
        ids = None if body.all else body.ids

        def run(job: Job) -> int:
            job.begin("내보내는 중")
            return cli.export_songs(
                Path(body.folder), ids, body.overwrite, job.say, job.progress
            )

        # 내보내기는 곡을 바꾸지 않지만, 화면에서 일은 한 번에 하나만 보인다
        return start("export", run, turn=False)

    # ── 일

    def start(
        name: str,
        command: Callable[[Job], int],
        first: Callable[[], None] | None = None,
        *,
        turn: bool = True,
    ) -> dict[str, object]:
        """차례를 잡은 뒤에만 `first`를 하고 일을 띄운다.

        차례가 없으면(409) `first`도 하지 않는다.
        """
        with lock:
            now = state["job"]
            if now is not None and now.code is None:
                raise HTTPException(409, f"{now.command}이 아직 돌고 있어요")
            held = None
            if turn:
                try:
                    held = take_turn(f"화면의 {name}")
                except Busy as e:  # 명령줄에서 돌고 있다
                    raise HTTPException(409, str(e)) from None
            if first is not None:
                try:
                    guard(first)
                except BaseException:
                    if held:
                        held.close()
                    raise
            cli.STOP.clear()
            job = state["job"] = Job(name)

        def work() -> None:
            try:
                job.code = command(job)
            except Over as e:
                job.over = True
                job.say(f"✕ {e}")
                job.code = 1
            except KeyboardInterrupt:
                job.say("! 멈췄어요. 다시 하면 이어서 해요")
                job.code = 1
            except (Problem, CloudProblem) as e:  # 우리가 쓴 말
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
                if held:
                    held.close()

        threading.Thread(target=work, daemon=True).start()
        return {"command": name}

    def ingest_step(job: Job, over: bool) -> int:
        job.begin("올리는 중")
        code = cli.ingest(basket, True, job.say, over=over, progress=job.progress)
        if code == 0:
            basket.clear()
        return code

    steps: dict[str, Callable[[Job, bool], int]] = {
        "ingest": ingest_step,
        "lyrics": lambda job, _over: (
            job.begin("가사 다듬는 중", _polish_left()),
            cli._lyrics(say=job.say, progress=job.progress),
        )[1],
        "mp3": lambda job, _over: (
            job.begin("mp3 만드는 중"),
            cli._mp3(say=job.say, progress=job.progress),
        )[1],
    }
    _STEPS.update(steps)

    @app.post("/api/jobs/stop")
    def stop() -> dict[str, bool]:
        """지금 일을 곡과 곡 사이에서 멈춘다."""
        job = state["job"]
        running = job is not None and job.code is None
        if running:
            cli.STOP.set()
        return {"stopping": running}

    @app.post("/api/jobs/{name}")
    def begin(name: str, body: Start) -> dict[str, object]:
        if name not in _JOBS:
            raise HTTPException(404, f"없는 일: {name}")
        if name == "ingest" and not guard(
            lambda: basket.plan(cli.known(store())).ready
        ):
            raise HTTPException(400, "안 맞는 곡이 있어요. 아직 넣지 않았어요")

        def run(job: Job) -> int:
            for one in _JOBS[name]:
                if code := _STEPS[one](job, body.over):
                    return code  # 앞 단계가 실패하면 뒤 단계를 하지 않는다
            return 0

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
        for extra in ("fonts",):
            if (SCREEN / extra).is_dir():
                app.mount(f"/{extra}", StaticFiles(directory=SCREEN / extra), extra)

        @app.get("/{path:path}")
        def screen(path: str) -> FileResponse:
            return FileResponse(SCREEN / "index.html")

    return app


# 화면에서 부르는 오래 걸리는 일의 단계. 명령줄의 명령과 같은 함수다.
# create_app이 채운다
_STEPS: dict[str, Callable[[Job, bool], int]] = {}
_JOBS: dict[str, tuple[str, ...]] = {
    "ingest": ("ingest",),
    "lyrics": ("lyrics",),
    "finish": ("lyrics", "mp3"),  # 확인 필요에서 도장을 찍은 뒤
    "run": ("ingest", "lyrics", "mp3"),
}


def _unsure_words(store: cloud.Store) -> list[dict[str, str]]:
    """판정자가 모른다고 한 말 가운데 골든셋에 답이 없는 것. 같은 짝은 한 번만."""
    known = {(p.before, p.after) for p in golden.read()}
    seen: dict[tuple[str, str], dict[str, str]] = {}
    for r in store.rows("unsure"):
        before, after, no = r["before"], r["after"], r["line_no"]
        lines = r["lyrics"].split("\n")
        line = lines[no - 1] if 0 < no <= len(lines) else ""
        if (before, after) not in known and (before, after) not in seen:
            seen[before, after] = {
                "before": before,
                "after": after,
                "line": line,
                "where": r["place"],
            }
    return list(seen.values())


def serve(port: int = PORT) -> None:
    """같은 맥 안에서만 서버를 연다."""
    import uvicorn

    uvicorn.run(create_app(port), host=HOST, port=port, log_level="warning")
