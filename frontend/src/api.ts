/**
 * 화면이 맥 안의 서버(127.0.0.1)를 부르는 길. 쓰기는 늘 JSON으로 보낸다(서버가 폼 요청을 거부한다).
 *
 * 원본은 Cloudflare에 있다(ADR-0011). 화면은 Cloudflare에 바로 붙지 않고, 열쇠를 모른다.
 * 앨범아트도 이 서버를 거쳐 받는다(`Song.art`는 `/api/art/<번호>` 주소다).
 *
 * 인터넷이 끊기면 서버가 503과 `{ offline: true }`를 준다. 화면은 빈 보관함이 아니라
 * "인터넷에 연결되지 않았어요"와 다시 해 보기 단추를 보인다(`Offline`).
 */

export type Song = {
	id: number;
	title: string;
	artist: string;
	album: string;
	seconds: number;
	/** 앨범아트 주소(`/api/art/<앨범 번호>`). 보일 때 불러온다 */
	art: string;
	/** 검사를 통과한 완성 mp3가 있다. 내보내기는 이 곡만 된다 */
	done: boolean;
};

export type Detail = Song & {
	lyrics: string;
	raw: string;
	verified: boolean;
	source: "애플" | "벅스";
};

export type Usage = {
	/** 이 보관함의 파일이 R2에서 쓰는 바이트. 계정 전체가 아니다(Worker가 계정 사용량을 읽지 못함) */
	bytes: number;
	/** 넘으면 알린다(9GB) */
	warn: number;
	/** 넘으면 "넘겨도 돼요"를 고르기 전까지 올리지 않는다(9.8GB) */
	block: number;
};

export type Status = {
	songs: number;
	albums: number;
	artists: number;
	seconds: number;
	/** 확인 필요 수: 도장 없는 곡 + 답하지 않은 말 */
	review: number;
	unverified: number;
	unpolished: number;
	usage: Usage;
};

export type Word = {
	before: string;
	after: string;
	line: string;
	where: string;
};

export type Review = { songs: Song[]; words: Word[] };

/** 서버에서 도는 일 하나. 가사 다듬기, mp3 만들기, 넣기, 내보내기 모두 같은 모양이다 */
export type Job = {
	command: "ingest" | "lyrics" | "finish" | "run" | "export" | "words";
	/** 끝났으면 0(성공)이나 1(실패). 도는 중이면 null */
	code: number | null;
	/** 지금 하는 단계(예: "올리는 중", "가사 다듬는 중") */
	stage: string;
	/** 지금 하는 곡 이름. 없으면 빈 글 */
	current: string;
	done: number;
	total: number | null;
	/** 사람이 읽을 문장. 예외 원문은 들어가지 않는다 */
	problems: string[];
	/** 사용량이 한도를 넘어 멈췄다. "넘겨도 돼요"를 고르면 `over: true`로 다시 시작한다 */
	over?: boolean;
};

export type Answer = { before: string; after: string; right: boolean };

export type Change = {
	before: string;
	after: string;
	songs: number;
	where: string;
};

// ── 노래 넣기: 고른 파일과 붙여 넣은 글을 모아 곡마다 짝짓는다

export type FileKind = "list" | "lyrics" | "mp3" | "art";

/** 받은 파일 하나(고르거나 놓은 것, 붙여 넣은 글). 파일 내용은 서버에만 있다 */
export type Picked = {
	id: string;
	name: string;
	kind: FileKind;
	/** 어느 곡에도 짝지어지지 않았다. 화면이 곡을 고르게 한다 */
	unused: boolean;
};

/** 넣을 곡 하나. problems가 비어 있어야 넣을 수 있다 */
export type Planned = {
	/** 이 계획 안에서의 이름. 고치기와 빼기에 쓴다 */
	key: string;
	title: string;
	artist: string;
	album: string;
	/** "4:23" */
	length: string;
	source: "애플" | "벅스";
	/** 짝지은 파일 이름. 없으면 null */
	mp3: string | null;
	lyrics: string | null;
	art: string | null;
	/** mp3의 실제 길이(초). 못 읽었으면 null */
	mp3Seconds: number | null;
	/** 이미 보관함에 있는 곡이면 참(넣으면 고친다) */
	exists: boolean;
	/** 안 맞는 까닭. 예: "mp3가 없어요", "적은 길이와 mp3 길이가 1.4초 달라요" */
	problems: string[];
};

export type Plan = {
	/** 서버가 계획을 바꿀 때마다 는다. 파일을 놓은 뒤 이 값이 바뀔 때까지 다시 읽는다 */
	version: number;
	/** 안 맞는 곡이 먼저 온다 */
	songs: Planned[];
	files: Picked[];
	/** 받지 않은 파일과 까닭. 예: { name: "a.wav", why: "mp3, txt, jpg, png만 받아요" } */
	refused: { name: string; why: string }[];
};

/** 한 곡 넣기의 네 칸과 가사 */
export type OneSong = {
	title: string;
	artist: string;
	album: string;
	/** "4:23" */
	length: string;
	source: "애플" | "벅스";
	/** 붙여 넣은 가사. 빈 글이면 고른 txt에서 찾는다(연주곡은 공백만 든 txt) */
	lyrics: string;
};

export type EditForm = {
	title: string;
	artist: string;
	album: string;
	length: string;
	source: "애플" | "벅스";
	/** 원본 가사(붙여 넣은 그대로) */
	lyrics: string;
	/** 새 앨범아트나 mp3로 바꾸려면 true. 서버가 파일 고르기 창을 연다 */
	newArt: boolean;
	newMp3: boolean;
};

export type ExportWhich = { all: true } | { ids: number[] };

/** 내보내기 전에 본 것: 이미 있는 파일 이름. 덮어쓸지 물은 뒤 시작한다 */
export type ExportCheck = {
	folder: string | null;
	songs: number;
	existing: string[];
};

export type NewVersion = { now: string; new: string | null; notes?: string };
export type Installed = { ok: boolean; why?: string };

/** 인터넷이 끊겼을 때 던진다. 화면은 다시 해 보기 단추를 보인다 */
export class Offline extends Error {
	constructor() {
		super("인터넷에 연결되지 않았어요");
	}
}

async function call<T>(path: string, body?: unknown): Promise<T> {
	let res: Response;
	try {
		res = await fetch(path, {
			method: body === undefined ? "GET" : "POST",
			headers: body === undefined ? {} : { "Content-Type": "application/json" },
			body: body === undefined ? undefined : JSON.stringify(body),
		});
	} catch {
		throw new Error("앱 안의 서버에 닿지 않았어요. 앱을 다시 열어 주세요.");
	}
	const data = await res.json().catch(() => null);
	if (res.status === 503 && data?.offline) throw new Offline();
	if (!res.ok) {
		const why = data && typeof data.detail === "string" ? data.detail : "";
		throw new Error(why || "예상하지 못한 문제로 멈췄어요. 다시 해 보세요.");
	}
	return data as T;
}

type Started = { command: string | null };

export const api = {
	status: () => call<Status>("/api/status"),
	songs: () => call<Song[]>("/api/songs"),
	song: (id: number) => call<Detail>(`/api/songs/${id}`),
	review: () => call<Review>("/api/review"),
	verify: (ids: number[]) =>
		call<{ code: number }>("/api/verify", { track_ids: ids }),
	answer: (answers: Answer[]) =>
		call<Started>("/api/review/words", { answers }),
	/** 고치기. 이름을 고치면 확인 도장이 지워진다 */
	edit: (id: number, f: EditForm) =>
		call<{ did: string }>(`/api/songs/${id}`, f),

	// 노래 넣기
	plan: () => call<Plan>("/api/ingest"),
	/** 파일 고르기 창을 연다(여러 개). 고르지 않으면 계획이 그대로다 */
	choose: () => call<Plan>("/api/ingest/choose", {}),
	paste: (kind: "list" | "lyrics", text: string) =>
		call<Plan>("/api/ingest/paste", { kind, text }),
	one: (s: OneSong) => call<Plan>("/api/ingest/one", s),
	/** 짝이 없는 파일을 곡에 붙인다 */
	assign: (file: string, song: string) =>
		call<Plan>("/api/ingest/assign", { file, song }),
	/** 곡 한 줄을 고친다(곡명, 가수, 앨범, 길이, 출처) */
	fix: (song: string, s: Omit<OneSong, "lyrics">) =>
		call<Plan>("/api/ingest/fix", { song, ...s }),
	removeSong: (song: string) => call<Plan>("/api/ingest/remove", { song }),
	removeFile: (file: string) => call<Plan>("/api/ingest/remove-file", { file }),
	clear: () => call<Plan>("/api/ingest/clear", {}),

	/** 일 시작. ingest는 계획에 안 맞는 곡이 하나라도 있으면 거부한다 */
	start: (name: "ingest" | "run" | "finish" | "lyrics", over = false) =>
		call<Started>(`/api/jobs/${name}`, { over }),
	/** 지금 일을 곡과 곡 사이에서 멈춘다 */
	stop: () => call<{ stopping: boolean }>("/api/jobs/stop", {}),
	job: () => call<Job | null>("/api/jobs/current"),

	// 내보내기: 폴더를 고르고, 이미 있는 파일을 알려 준 뒤 시작한다
	exportCheck: (which: ExportWhich) =>
		call<ExportCheck>("/api/export/check", which),
	exportStart: (which: ExportWhich, folder: string, overwrite: boolean) =>
		call<Started>("/api/jobs/export", { ...which, folder, overwrite }),

	toLabel: () => call<Change[]>("/api/label"),
	label: (a: Answer) => call<{ total: number }>("/api/label", a),
	// 맥 앱 창에서만 있는 것. 브라우저에서 열면 app이 거짓이다
	inApp: () => call<{ app: boolean }>("/api/app"),
	quit: (when: "after" | "now" | "cancel") =>
		call<{ when: string }>("/api/app/quit", { when }),
	newVersion: () => call<NewVersion>("/api/app/update"),
	install: () => call<Installed>("/api/app/update", {}),
};
