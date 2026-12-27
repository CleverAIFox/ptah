/** 서버(ptah serve)를 부른다. 쓰기는 늘 JSON으로 보낸다(서버가 폼 요청을 거부한다). */

export type Song = {
	id: number;
	title: string;
	artist: string;
	album: string;
	seconds: number;
	art: string;
};

export type Detail = Song & { lyrics: string; raw: string; verified: boolean };

export type Status = {
	songs: number;
	albums: number;
	artists: number;
	seconds: number;
	review: number;
};

export type Word = {
	before: string;
	after: string;
	line: string;
	where: string;
};

export type Review = { songs: Song[]; words: Word[] };

export type Job = {
	command: string;
	code: number | null;
	stage: string;
	done: number;
	total: number | null;
	problems: string[];
};

export type Folders = { raw: string; done: string };

export type Answer = { before: string; after: string; right: boolean };

export type Change = {
	before: string;
	after: string;
	songs: number;
	where: string;
};

export type SongForm = {
	title: string;
	artist: string;
	album: string;
	length: string;
	lyrics: string;
};

async function call<T>(path: string, body?: unknown): Promise<T> {
	const res = await fetch(path, {
		method: body === undefined ? "GET" : "POST",
		headers: body === undefined ? {} : { "Content-Type": "application/json" },
		body: body === undefined ? undefined : JSON.stringify(body),
	});
	const data = await res.json().catch(() => null);
	if (!res.ok) {
		const why = data && typeof data.detail === "string" ? data.detail : "";
		throw new Error(
			why || "서버에 닿지 않았어요. ptah serve가 켜져 있는지 봐 주세요.",
		);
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
	add: (f: SongForm, art: string) =>
		call<{ did: string }>("/api/songs", { ...f, art, source: "애플" }),
	edit: (id: number, f: SongForm, art: string | null, mp3: string | null) =>
		call<{ did: string }>(`/api/songs/${id}`, { ...f, art, mp3 }),
	putMp3: (artist: string, title: string, data: string) =>
		call<{ file: string; seconds: number | null }>("/api/mp3", {
			artist,
			title,
			data,
		}),
	mp3: (artist: string, title: string) =>
		call<{ seconds: number | null; file: string }>(
			`/api/mp3?${new URLSearchParams({ artist, title })}`,
		),
	start: (name: "run" | "finish") => call<Started>(`/api/jobs/${name}`, {}),
	importFolder: () =>
		call<Started>("/api/import", {
			prompt: "가져올 노래가 있는 폴더를 고르세요",
		}),
	job: () => call<Job | null>("/api/jobs/current"),
	folders: () => call<Folders>("/api/folders"),
	setFolders: (f: Folders) => call<Folders>("/api/folders", f),
	chooseFolder: (prompt: string) =>
		call<{ path: string | null }>("/api/choose-folder", { prompt }),
	toLabel: () => call<Change[]>("/api/label"),
	label: (a: Answer) => call<{ total: number }>("/api/label", a),
	// 맥 앱 창에서만 있는 것. 브라우저에서 열면 app이 거짓이다
	inApp: () => call<{ app: boolean }>("/api/app"),
	quit: (when: "after" | "now" | "cancel") =>
		call<{ when: string }>("/api/app/quit", { when }),
	newVersion: () => call<NewVersion>("/api/app/update"),
	install: () => call<Installed>("/api/app/update", {}),
};

/** 새 판. new가 없으면 지금 것이 가장 새것이거나 인터넷이 없다. */
export type NewVersion = { now: string; new: string | null; notes?: string };

/** 바꾼 결과. ok가 거짓이면 옛 앱이 그대로다. */
export type Installed = { ok: boolean; why?: string };

/** 파일을 base64로. */
export async function base64(blob: Blob): Promise<string> {
	const bytes = new Uint8Array(await blob.arrayBuffer());
	let text = "";
	for (let i = 0; i < bytes.length; i += 0x8000) {
		text += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
	}
	return btoa(text);
}
