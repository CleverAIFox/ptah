/**
 * 문이 지키는 것: 열쇠, 문장 목록, 한 묶음, 파일(지문, 덮어쓰기, 형식, 한도), 정리.
 */

import { env } from "cloudflare:workers";
import { describe, expect, it } from "vitest";
import { lowerKey } from "../src/check";
import { BLOCK_BYTES, sniff } from "../src/files";
import {
	addSong,
	call,
	JPEG,
	KEY,
	MP3,
	PNG,
	put,
	sha256,
	song,
	sql,
} from "./help";
import lower from "./lower.json";

describe("열쇠", () => {
	for (const [what, key] of [
		["없음", null],
		["틀림", "x".repeat(40)],
		["앞만 같음", KEY.slice(0, -1)],
		["더 김", `${KEY}x`],
	] as const) {
		it(`${what}이면 아무것도 알려 주지 않는다`, async () => {
			for (const [path, method] of [
				["/sql", "POST"],
				["/usage", "GET"],
				[`/files/${"a".repeat(64)}`, "GET"],
				["/nothing", "GET"],
				["/test/reset", "POST"],
			]) {
				const r = await call(
					path,
					{ method, body: method === "POST" ? "{}" : undefined },
					key,
				);
				expect(r.status).toBe(401);
				expect(await r.text()).toBe("");
			}
		});
	}
	it("Worker에 열쇠가 없으면 아무도 못 들어온다", async () => {
		const { default: worker } = await import("../src/index");
		const r = await worker.fetch(new Request("https://ptah.test/usage"), {
			...env,
			PTAH_API_KEY: "",
		});
		expect(r.status).toBe(401);
	});
});

describe("문장", () => {
	it("목록에 없는 문장은 돌리지 않는다", async () => {
		const r = await sql({ name: "DROP TABLE track" });
		expect(r.status).toBe(400);
		const p = await sql({ name: "__proto__" });
		expect(p.status).toBe(400);
	});
	it("모르는 값을 섞으면 거부한다", async () => {
		const r = await sql({ name: "status", params: { x: 1 } });
		expect(r.status).toBe(400);
	});
	it("있어야 할 값이 없으면 거부한다", async () => {
		const r = await sql({ name: "song", params: {} });
		expect(r.status).toBe(400);
	});
	it("묶음의 하나가 틀리면 아무것도 바뀌지 않는다", async () => {
		const s = await song();
		const r = await sql(
			{ name: "add_album", params: { album: s.album, art_key: s.art_key } },
			{ name: "add_track", params: s },
			{ name: "add_keep", params: { word: "말" } },
			{ name: "add_keep", params: { word: "말" } }, // 같은 말 두 번: 유일 위반
		);
		expect(r.status).toBe(409);
		const n = await env.DB.prepare(
			"SELECT (SELECT count(*) FROM track) + (SELECT count(*) FROM album) + (SELECT count(*) FROM lyrics_keep) AS n",
		).first<{ n: number }>();
		expect(n?.n).toBe(0);
	});
	it("읽은 줄을 돌려준다", async () => {
		await addSong();
		const r = await sql({ name: "songs" });
		expect(r.body.results[0].rows[0]).toMatchObject({
			track_id: 1,
			title: "말랑",
			artist: "Tokki",
		});
	});
	it("SQL의 같은 이름은 같은 값이 된다", async () => {
		await addSong();
		const r = await sql({
			name: "find_track",
			params: { title: "말랑", artist: "TOKKI" },
		});
		expect(r.body.results[0].rows).toEqual([{ track_id: 1 }]);
	});
});

describe("소문자 열쇠는 파이썬 str.lower와 같다", () => {
	it("모든 코드 포인트", () => {
		const changed = lower.changed as Record<string, string>;
		const wrong: string[] = [];
		for (let cp = 0; cp < 0x110000; cp++) {
			if (cp >= 0xd800 && cp <= 0xdfff) continue;
			const c = String.fromCodePoint(cp);
			const want = changed[cp.toString(16)] ?? c;
			if (lowerKey(c) !== want) wrong.push(cp.toString(16));
		}
		expect(wrong).toEqual([]);
	});
	it("문맥에 따라 바뀌는 것(끝 시그마 등)", () => {
		for (const [from, want] of Object.entries(
			lower.context as Record<string, string>,
		)) {
			expect(lowerKey(from)).toBe(want);
		}
	});
});

describe("파일", () => {
	it("이름은 내용의 sha256이어야 한다", async () => {
		const wrong = "0".repeat(64);
		const r = await call(`/files/${wrong}`, {
			method: "PUT",
			body: JPEG,
			headers: { "Content-Length": String(JPEG.length) },
		});
		expect(r.status).toBe(400);
		expect(await env.FILES.head(wrong)).toBeNull();
		const n = await env.DB.prepare("SELECT count(*) AS n FROM file").first<{
			n: number;
		}>();
		expect(n?.n).toBe(0);
	});
	it("이름 모양이 아니면 거부한다", async () => {
		for (const bad of [
			"abc",
			"A".repeat(64),
			`${"a".repeat(63)}g`,
			"..%2f..%2fx",
		]) {
			const r = await call(`/files/${bad}`, { method: "GET" });
			expect(r.status).not.toBe(200);
		}
	});
	it("같은 파일은 다시 올려도 하나다", async () => {
		const a = await put(JPEG);
		const b = await put(JPEG);
		expect(a.body.existed).toBe(false);
		expect(b.body.existed).toBe(true);
		const n = await env.DB.prepare("SELECT count(*) AS n FROM file").first<{
			n: number;
		}>();
		expect(n?.n).toBe(1);
	});
	it("R2에 있는 것을 덮어쓰지 않는다", async () => {
		const key = await sha256(PNG);
		await env.FILES.put(key, PNG); // D1에 적기 전에 멈춘 올리기
		const r = await put(PNG);
		expect(r.status).toBe(200);
		const got = await env.FILES.get(key);
		if (!got) throw new Error("R2에 없다");
		expect(new Uint8Array(await got.arrayBuffer())).toEqual(PNG);
		expect(r.body.mime).toBe("image/png");
	});
	it("받은 그대로 돌려준다", async () => {
		const { key } = await put(MP3);
		const r = await call(`/files/${key}`);
		expect(r.headers.get("Content-Type")).toBe("audio/mpeg");
		expect(await sha256(new Uint8Array(await r.arrayBuffer()))).toBe(key);
	});
	it("D1에 없는 파일은 없다고 한다", async () => {
		const key = await sha256(PNG);
		await env.FILES.put(key, PNG);
		expect((await call(`/files/${key}`)).status).toBe(404);
	});
	it("형식이 아니면 R2에서도 지운다", async () => {
		const text = new TextEncoder().encode("그냥 글입니다");
		const r = await put(text);
		expect(r.status).toBe(415);
		expect(await env.FILES.head(r.key)).toBeNull();
	});
	it("형식은 앞 바이트로 가린다", () => {
		expect(sniff(JPEG)).toBe("image/jpeg");
		expect(sniff(PNG)).toBe("image/png");
		expect(sniff(MP3)).toBe("audio/mpeg");
		expect(sniff(new Uint8Array([0xff, 0xfb, 0x90]))).toBe("audio/mpeg");
		expect(sniff(new TextEncoder().encode("GIF89a"))).toBeNull();
		expect(sniff(new Uint8Array([0xff, 0xd8]))).toBeNull();
	});
	it("한도를 넘기면 고르지 않는 한 막는다", async () => {
		await put(JPEG);
		await env.DB.prepare("UPDATE file SET size = ?1").bind(BLOCK_BYTES).run();
		const r = await put(PNG);
		expect(r.status).toBe(409);
		expect(r.body.error).toBe("over");
		const ok = await put(PNG, { "X-Ptah-Over": "yes" });
		expect(ok.status).toBe(200);
	});
	it("쓴 양을 알려 준다", async () => {
		await put(JPEG);
		const r = await call("/usage");
		expect(await r.json()).toMatchObject({
			bytes: JPEG.length,
			files: 1,
			warn: 9e9,
			block: 9.8e9,
		});
	});
});

describe("안 쓰는 파일 정리", () => {
	it("곡이 가리키는 파일은 남긴다", async () => {
		await addSong();
		const r = await (await call("/cleanup", { method: "POST" })).json();
		expect(r).toMatchObject({ marked: 0, deleted: 0 });
	});
	it("안 쓰게 된 때를 적고 7일 뒤에 지운다", async () => {
		await addSong();
		const s = await song();
		const old = s.mp3_key;
		const other = await put(new Uint8Array([...MP3, 1]));
		const changed = await sql({
			name: "change_track",
			params: { ...s, track_id: 1, mp3_key: other.key, sound: "b".repeat(64) },
		});
		expect(changed.body.results[0].changes).toBeGreaterThan(0); // D1은 트리거가 바꾼 줄도 센다
		let r = await (await call("/cleanup", { method: "POST" })).json();
		expect(r).toMatchObject({ marked: 1, deleted: 0 });
		expect(await env.FILES.head(old)).not.toBeNull();
		await env.DB.prepare(
			"UPDATE file SET unused_since = datetime('now', '-6 days') WHERE file_key = ?1",
		)
			.bind(old)
			.run();
		r = await (await call("/cleanup", { method: "POST" })).json();
		expect(r).toMatchObject({ deleted: 0 });
		await env.DB.prepare(
			"UPDATE file SET unused_since = datetime('now', '-8 days') WHERE file_key = ?1",
		)
			.bind(old)
			.run();
		r = await (await call("/cleanup", { method: "POST" })).json();
		expect(r).toMatchObject({ deleted: 1 });
		expect(await env.FILES.head(old)).toBeNull();
		expect(await env.FILES.head(other.key)).not.toBeNull();
	});
	it("다시 쓰게 되면 때를 지운다", async () => {
		const { key } = await put(PNG);
		await call("/cleanup", { method: "POST" });
		await addSong({ art_key: key });
		const r = await (await call("/cleanup", { method: "POST" })).json();
		expect(r).toMatchObject({ revived: 1 });
	});
});

describe("시험용 비우기", () => {
	it("시험 표시가 없으면 없다", async () => {
		const { default: worker } = await import("../src/index");
		const r = await worker.fetch(
			new Request("https://ptah.test/test/reset", {
				method: "POST",
				headers: { Authorization: `Bearer ${KEY}` },
			}),
			{ ...env, PTAH_TEST: undefined },
		);
		expect(r.status).toBe(404);
	});
});
