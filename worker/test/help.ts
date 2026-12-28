import { exports } from "cloudflare:workers";

export const KEY = "not-a-secret-test-key-aaaaaaaaaaaaaaaaaaaa";
const BASE = "https://ptah.test";

export function call(
	path: string,
	init: RequestInit = {},
	key: string | null = KEY,
): Promise<Response> {
	const headers = new Headers(init.headers);
	if (key !== null) headers.set("Authorization", `Bearer ${key}`);
	return exports.default.fetch(new Request(BASE + path, { ...init, headers }));
}

// 응답 본문. 시험마다 보는 칸이 달라 느슨하게 둔다
// biome-ignore lint/suspicious/noExplicitAny: 시험에서만 쓴다
export type Body = any;

export type Step = { name: string; params?: Record<string, unknown> };

export async function sql(
	...steps: Step[]
): Promise<{ status: number; body: Body }> {
	const r = await call("/sql", {
		method: "POST",
		body: JSON.stringify({ steps }),
	});
	return { status: r.status, body: await r.json() };
}

export async function sha256(data: Uint8Array): Promise<string> {
	const d = await crypto.subtle.digest("SHA-256", data);
	return [...new Uint8Array(d)]
		.map((b) => b.toString(16).padStart(2, "0"))
		.join("");
}

export const JPEG = new Uint8Array([
	0xff, 0xd8, 0xff, 0xe0, 0, 16, 74, 70, 73, 70, 0, 1, 1, 0, 0, 1,
]);
export const PNG = new Uint8Array([
	0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0, 0, 0, 13, 73, 72, 68, 82,
]);
export const MP3 = new Uint8Array([
	0x49, 0x44, 0x33, 3, 0, 0, 0, 0, 0, 0, 0xff, 0xfb, 0x90, 0x64, 0, 0,
]);

export async function put(
	data: Uint8Array,
	extra: Record<string, string> = {},
): Promise<{ status: number; body: Body; key: string }> {
	const key = await sha256(data);
	const r = await call(`/files/${key}`, {
		method: "PUT",
		body: data,
		headers: { "Content-Length": String(data.length), ...extra },
	});
	return { status: r.status, body: await r.json(), key };
}

/** 앨범아트와 mp3를 올리고 한 곡을 넣는 묶음의 값 */
export async function song(
	over: Record<string, unknown> = {},
	art: Uint8Array = JPEG,
	mp3: Uint8Array = MP3,
) {
	const a = await put(art);
	const m = await put(mp3);
	return {
		title: "말랑",
		artist: "Tokki",
		album: "말랑 - Single",
		art_key: a.key,
		duration_ms: 263000,
		source: "애플",
		raw: "첫 줄\n둘째 줄",
		lyrics: "첫 줄\n둘째 줄",
		mp3_key: m.key,
		mp3_ms: 263000,
		sound: "a".repeat(64),
		...over,
	};
}

export async function addSong(over: Record<string, unknown> = {}) {
	const s = await song(over);
	return sql(
		{ name: "add_album", params: { album: s.album, art_key: s.art_key } },
		{ name: "add_track", params: s },
	);
}
