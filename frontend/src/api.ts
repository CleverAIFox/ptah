// 화면이 부르는 서버(backend/src/ptah/server.py). 같은 맥의 127.0.0.1에만 붙는다.
// 열쇠도 서명한 주소도 화면에는 오지 않는다. mp3와 앨범아트도 이 서버가 넘겨 준다.

export type Song = {
	id: number;
	title: string;
	artist: string;
	album: string;
	albumId: number;
	seconds: number;
	/** 앨범아트 주소. 그림이 바뀌면 주소도 바뀐다 */
	art: string;
	verified: boolean;
};

export type Edit = {
	line: number;
	before: string;
	after: string;
	applied: boolean;
	verdict: string;
};

export type Detail = Song & {
	lyrics: string;
	source: "애플" | "벅스";
	edits: Edit[];
};

export type Playlist = { id: number; name: string; tracks: number[] };

/** 보관함을 여는 중(opening), 깨우는 중(waking), 열림(ready), 연결 안 됨(offline) 등 */
export type OpenState =
	"opening" | "waking" | "ready" | "offline" | "asleep" | "error";

export type Status = {
	state: OpenState;
	text: string;
	/** 깨우기 진행(0~1) */
	done: number;
	songs?: number;
	albums?: number;
	artists?: number;
	seconds?: number;
	review?: number;
	usage?: { bytes: number; files: number; warn: number; block: number };
	db?: { bytes: number; warn: number };
	backup?: { pending: boolean; last: string | null; warn: string | null };
	undo?: { id: number; kind: string; songs: number } | null;
	/** 고아 정리가 지우지 않고 알린 것, 버킷에 없는 mp3 */
	alerts?: string[];
	/** 켠 뒤 Object Storage 요청 수(무료 한도를 잰다) */
	requests?: { all: number; list: number };
	/** 끝나지 않은 노래 추가 */
	pending?: string[];
};

export type Job = {
	command: "노래 추가" | "수정" | "원래대로" | "다운로드";
	code: number | null;
	/** 노래 추가의 단계(1~7). 다른 일은 0 */
	step: number;
	stage: string;
	current: string;
	done: number;
	total: number | null;
	problems: string[];
	message: string;
	left: string[];
	/** 함께 넣기의 결과: 새 곡과 mp3 바꾸기를 따로 */
	parts?: JobPart[];
};

export type JobPart = {
	name: string;
	ok: boolean;
	message: string;
	problems: string[];
};

export type Word = {
	trackId: number;
	line: number;
	before: string;
	after: string;
	text: string;
	where: string;
};

export type FileKind = "list" | "lyrics" | "mp3" | "art";

export type Picked = {
	id: string;
	name: string;
	kind: FileKind;
	unused: boolean;
};

export type Planned = {
	key: string;
	title: string;
	artist: string;
	album: string;
	length: string;
	source: "애플" | "벅스";
	mp3: string | null;
	lyrics: string | null;
	art: string | null;
	mp3Seconds: number | null;
	/** 320kbps가 아니면 실제 값("192kbps예요"). 막지 않는다 */
	quality?: string | null;
	/** 48kHz가 아니면 "48kHz로 맞춰요" */
	rate?: string | null;
	exists: boolean;
	problems: string[];
	/** 갈래: 새 곡, mp3만 바꾸기, 이미 있어요, 넣지 않음, 정할 것. 보관함이 닫혔으면 없다 */
	kind?: "new" | "replace" | "same" | "skip" | "decide";
	renames?: Rename[];
	questions?: Question[];
	/** 보관함의 그림을 쓴다 */
	libraryArt?: boolean;
	notes?: string[];
	open?: number;
};

export type Rename = {
	id: string;
	field: "artist" | "album";
	before: string;
	after: string;
	kept: boolean;
};

export type Question = {
	id: string;
	kind: "exists" | "match" | "album" | "artist" | "unseen";
	text: string;
	options: { value: string; label: string }[];
	answer: string | null;
	/** 답하기 전에는 시작할 수 없다 */
	blocking: boolean;
};

export type Plan = {
	version: number;
	songs: Planned[];
	files: Picked[];
	refused: { name: string; why: string }[];
	/** `새 곡 100 · mp3 바꾸기 2` */
	summary?: string;
	counts?: Record<"new" | "replace" | "same" | "skip" | "decide", number>;
	/** 정할 것 수 */
	open?: number;
	/** 시작해도 된다(서버가 정한다) */
	ready?: boolean;
	/** MusicBrainz로 가수를 확인하는 중 */
	checking?: { done: number; total: number } | null;
	/** MusicBrainz에 묻지 못한 가수 수(「후보 없음」과 다르다) */
	unchecked?: number;
};

/** 고칠 값. 비운 칸(undefined)은 그대로 둔다. 앨범아트는 base64 */
export type Change = {
	title?: string;
	artist?: string;
	album?: string;
	length?: string;
	source?: "애플" | "벅스";
	lyrics?: string;
	art?: string;
	/** 수정 창에서 고른 mp3로 바꾼다(한 곡만). 파일은 서버가 들고 있다 */
	mp3?: boolean;
};

/** 수정 창에서 고른 새 mp3 */
export type NewMp3 = {
	name: string;
	seconds: number | null;
	quality?: string | null;
	rate?: string | null;
};

export type OneSong = {
	title: string;
	artist: string;
	album: string;
	length: string;
	source: "애플" | "벅스";
	lyrics: string;
};

export type NewVersion = { now: string; new: string | null; notes?: string };

/** 서버가 준 까닭. 화면에 그대로 보여도 된다 */
export class Problem extends Error {
	readonly status: number;
	readonly offline: boolean;
	constructor(message: string, status: number, offline = false) {
		super(message);
		this.status = status;
		this.offline = offline;
	}
}

async function call<T>(path: string, body?: unknown): Promise<T> {
	let r: Response;
	try {
		r = await fetch(
			path,
			body === undefined
				? undefined
				: {
						method: "POST",
						headers: { "Content-Type": "application/json" },
						body: JSON.stringify(body),
					},
		);
	} catch {
		throw new Problem("Ptah 서버에 닿지 않아요", 0, true);
	}
	if (!r.ok) {
		const got = await r.json().catch(() => ({}));
		const detail =
			typeof got.detail === "string" ? got.detail : "요청을 받지 못했어요";
		throw new Problem(detail, r.status, Boolean(got.offline));
	}
	return r.json() as Promise<T>;
}

type Started = { command: string | null };

export const api = {
	status: () => call<Status>("/api/status"),
	reopen: () => call<{ state: OpenState }>("/api/reopen", {}),
	songs: () => call<Song[]>("/api/songs"),
	song: (id: number) => call<Detail>(`/api/songs/${id}`),
	play: (id: number) => `/api/play/${id}`,
	edit: (ids: number[], change: Change) =>
		call<Started>("/api/edit", { ids, ...change }),
	// 수정 창이 열려 있는 동안 창에 놓은 mp3는 그 창의 mp3 칸으로 간다
	dropToEdit: (edit: boolean) =>
		call<{ ok: boolean }>("/api/edit/drop", { edit }),
	pickMp3: () => call<NewMp3 | null>("/api/edit/mp3/pick", {}),
	chosenMp3: () => call<NewMp3 | null>("/api/edit/mp3"),
	clearMp3: () => call<{ ok: boolean }>("/api/edit/mp3/clear", {}),
	remove: (ids: number[]) => call<{ undo: number }>("/api/delete", { ids }),
	// 화면이 본 그 번호를 보낸다. 두 번 보내도 한 번만 되돌린다(ADR-0014)
	undo: (id: number) =>
		call<{ kind: string; songs: number; already: boolean }>("/api/undo", {
			id,
		}),
	playlists: () => call<Playlist[]>("/api/playlists"),
	newPlaylist: (name: string) =>
		call<{ id: number }>("/api/playlists", { name }),
	renamePlaylist: (id: number, name: string) =>
		call(`/api/playlists/${id}/name`, { name }),
	dropPlaylist: (id: number) => call(`/api/playlists/${id}/delete`, {}),
	setPlaylist: (id: number, ids: number[]) =>
		call(`/api/playlists/${id}/tracks`, { ids }),
	review: () => call<Word[]>("/api/review"),
	answer: (w: Word, right: boolean) =>
		call<Started>("/api/review", {
			track_id: w.trackId,
			line: w.line,
			before: w.before,
			after: w.after,
			right,
		}),
	plan: () => call<Plan>("/api/ingest"),
	pick: (kind: FileKind) => call<Plan>("/api/ingest/pick", { kind }),
	hint: (kind: FileKind, names: string[]) =>
		call<Plan>("/api/ingest/hint", { kind, names }),
	empty: (kind: FileKind) => call<Plan>("/api/ingest/empty", { kind }),
	paste: (kind: "list" | "lyrics", text: string) =>
		call<Plan>("/api/ingest/paste", { kind, text }),
	one: (song: OneSong) => call<Plan>("/api/ingest/one", song),
	assign: (file: string, song: string) =>
		call<Plan>("/api/ingest/assign", { file, song }),
	leave: (song: string) => call<Plan>("/api/ingest/remove", { song }),
	decide: (id: string, value: string | null) =>
		call<Plan>("/api/ingest/answer", { id, value }),
	keep: (id: string, keep: boolean) =>
		call<Plan>("/api/ingest/keep", { id, keep }),
	recheck: () => call<Plan>("/api/ingest/recheck", {}),
	clear: () => call<Plan>("/api/ingest/clear", {}),
	add: () => call<Started>("/api/batch", {}),
	resume: () => call<Started>("/api/batch/resume", {}),
	abandon: () => call<{ pending: string[] }>("/api/batch/abandon", {}),
	download: (ids: number[] | "all") =>
		call<Started>("/api/download", ids === "all" ? { all: true } : { ids }),
	job: () => call<Job | null>("/api/jobs/current"),
	pause: () => call<{ stopping: boolean }>("/api/jobs/stop", {}),
	inApp: () => call<{ app: boolean }>("/api/app"),
	quit: (when: "after" | "now" | "cancel") => call("/api/app/quit", { when }),
	update: () => call<NewVersion>("/api/app/update"),
	install: () => call<{ ok: boolean; why?: string }>("/api/app/update", {}),
};

/** 파일을 base64로(앨범아트를 서버에 보낼 때). */
export async function base64(file: Blob): Promise<string> {
	const bytes = new Uint8Array(await file.arrayBuffer());
	let text = "";
	for (let i = 0; i < bytes.length; i += 0x8000)
		text += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
	return btoa(text);
}
