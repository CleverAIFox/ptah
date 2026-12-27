/** 서버(ptah serve)를 부른다. 쓰기는 늘 JSON으로 보낸다(서버가 폼 요청을 거부한다). */

export type Song = {
	id: number;
	title: string;
	artist: string;
	album: string;
	seconds: number;
	source: string;
	verified: boolean;
	made: boolean;
	edits: number;
	unsure: number;
	lyrics: string;
	raw: string;
};

export type Edit = {
	line: number;
	before: string;
	after: string;
	applied: boolean;
	verdict: string | null;
};

export type Change = {
	before: string;
	after: string;
	songs: number;
	where: string;
	unsure: boolean;
};

export type Job = { command: string; lines: string[]; code: number | null };

export type Folders = { raw: string; done: string };

async function call<T>(path: string, body?: unknown): Promise<T> {
	const res = await fetch(path, {
		method: body === undefined ? "GET" : "POST",
		headers: body === undefined ? {} : { "Content-Type": "application/json" },
		body: body === undefined ? undefined : JSON.stringify(body),
	});
	const data = await res.json().catch(() => null);
	if (!res.ok) {
		const why =
			data && typeof data.detail === "string" ? data.detail : res.statusText;
		throw new Error(why);
	}
	return data as T;
}

export const api = {
	songs: () => call<Song[]>("/api/songs"),
	edits: (id: number) => call<Edit[]>(`/api/songs/${id}/edits`),
	changes: () => call<Change[]>("/api/changes"),
	folders: () => call<Folders>("/api/folders"),
	setFolders: (f: Folders) => call<Folders>("/api/folders", f),
	chooseFolder: (prompt: string) =>
		call<{ path: string | null }>("/api/choose-folder", { prompt }),
	start: (name: "run" | "add" | "lyrics" | "mp3") =>
		call<{ command: string }>(`/api/jobs/${name}`, {}),
	job: () => call<Job | null>("/api/jobs/current"),
	keep: (word: string) => call<{ command: string }>("/api/keep", { word }),
	mp3: (artist: string, title: string) =>
		call<{ seconds: number | null; file: string }>(
			`/api/mp3?${new URLSearchParams({ artist, title })}`,
		),
	addSong: (song: NewSong) =>
		call<{ did: string; backup: string | null }>("/api/songs", song),
	toLabel: () => call<Change[]>("/api/label"),
	label: (before: string, after: string, right: boolean) =>
		call<{ total: number }>("/api/label", { before, after, right }),
};

export type NewSong = {
	title: string;
	artist: string;
	album: string;
	length: string;
	source: string;
	lyrics: string;
	art: string;
};
