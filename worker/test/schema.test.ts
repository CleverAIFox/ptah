/**
 * 표가 지키는 것. SQLite 때(ADR-0009)의 보장을 D1에서 하나씩 다시 확인한다.
 *
 * 두 겹으로 본다.
 * - 문(Worker)으로 넣으면 막힌다: 400(Worker가 막음) 또는 409(D1이 막음).
 * - D1에 바로 넣어도 막힌다: 표의 CHECK, 유일 색인, 트리거. NFC 전체와 소문자 열쇠만 Worker 몫이다.
 */

import { env } from "cloudflare:workers";
import { describe, expect, it } from "vitest";
import { REASONS } from "../src/reason";
import { addSong, JPEG, MP3, PNG, put, song, sql } from "./help";

const NFD = (s: string) => s.normalize("NFD");

const BAD_NAMES = [
	"",
	" 앞",
	"뒤 ",
	"줄\n바꿈",
	"탭\t",
	"숨은\u00a0공백",
	"숨은\u200b공백",
	"\ufeff표시",
	"줄\u2028구분",
	"지움\u007f",
	NFD("자모"),
];

/** D1에 바로 쓰는 다른 도구 흉내. Worker를 거치지 않는다 */
async function direct(
	statement: string,
	...args: unknown[]
): Promise<string | null> {
	try {
		await env.DB.prepare(statement)
			.bind(...args)
			.run();
		return null;
	} catch (e) {
		return e instanceof Error ? e.message : String(e);
	}
}

async function fileRow(data: Uint8Array): Promise<string> {
	return (await put(data)).key;
}

async function directSong(
	title: string,
	extra: Partial<Record<string, unknown>> = {},
) {
	const art = await fileRow(JPEG);
	const mp3 = await fileRow(MP3);
	await direct(
		"INSERT INTO album (album_id, title, art_key) SELECT (SELECT n FROM free_album_id), ?1, ?2 WHERE NOT EXISTS (SELECT 1 FROM album WHERE title = ?1)",
		"앨범",
		art,
	);
	const v = {
		title,
		artist: "가",
		title_key: title.toLowerCase(),
		artist_key: "가",
		ms: 180000,
		source: "애플",
		raw: "",
		lyrics: "",
		mp3,
		...extra,
	};
	return direct(
		`INSERT INTO track (track_id, album_id, title, artist, title_key, artist_key, duration_ms, source, lyrics_raw, lyrics, mp3_key, sound_sha256, mp3_ms)
		 VALUES ((SELECT n FROM free_track_id), (SELECT album_id FROM album WHERE title = '앨범'), ?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, 180000)`,
		v.title,
		v.artist,
		v.title_key,
		v.artist_key,
		v.ms,
		v.source,
		v.raw,
		v.lyrics,
		v.mp3,
		"a".repeat(64),
	);
}

describe("1. 이름 칸: 빈칸, 앞뒤 공백, 숨은 공백, 자모 분리", () => {
	for (const bad of BAD_NAMES) {
		for (const column of ["album", "title", "artist"]) {
			it(`문이 ${column}=${JSON.stringify(bad)}를 막는다`, async () => {
				const r = await addSong({ [column]: bad });
				expect(r.status).toBe(400);
				expect(r.body.error).toBe("refused");
				const songs = await sql({ name: "status" });
				expect(songs.body.results[0].rows[0].songs).toBe(0);
			});
		}
		it(`지킬 말 ${JSON.stringify(bad)}도 막는다`, async () => {
			const r = await sql({ name: "add_keep", params: { word: bad } });
			expect(r.status).toBe(400);
		});
	}

	// NFD는 한글 자모 분리만 표가 막는다. 나머지 NFC 검사는 문이 한다
	for (const bad of BAD_NAMES) {
		it(`D1도 곡명 ${JSON.stringify(bad)}를 막는다`, async () => {
			const why = await directSong(bad, {
				title_key: bad.toLowerCase() || "x",
			});
			expect(why).toMatch(/track_title_clean|CHECK/);
		});
	}

	it("깨끗한 이름은 들어간다", async () => {
		const r = await addSong({
			album: "말랑 (Feat. 토끼구름) - Single",
			artist: "ORBU & 바위새",
		});
		expect(r.status).toBe(200);
	});

	it("고칠 때도 깨끗해야 한다", async () => {
		await addSong();
		const s = await song({ track_id: 1, title: "뒤 " });
		const r = await sql({ name: "change_track", params: s });
		expect(r.status).toBe(400);
	});

	it("라틴 문자 NFD(é)는 문이 막는다", async () => {
		const r = await addSong({ artist: NFD("Zoé") });
		expect(r.status).toBe(400);
		expect(r.body.detail).toContain("NFD");
	});
});

describe("2. 가사: 줄 끝 공백, 숨은 문자, 빈 줄 셋, NFD", () => {
	const bad = [
		"가\r\n나",
		"가\t나",
		"가\u00a0나",
		"가\u200b나",
		" 가",
		"가 ",
		"가 \n나",
		"가\n 나",
		"가  나",
		"가\n\n\n나",
		"\n가",
		"가\n",
		NFD("가사"),
	];
	for (const lyrics of bad) {
		it(`${JSON.stringify(lyrics)}를 막는다`, async () => {
			const r = await addSong({ raw: lyrics, lyrics });
			expect([400, 409]).toContain(r.status);
		});
		it(`D1도 ${JSON.stringify(lyrics)}를 막는다`, async () => {
			expect(await directSong("곡", { raw: lyrics, lyrics })).toMatch(
				/lyrics_is_clean/,
			);
		});
	}
	it("깨끗한 가사는 들어간다", async () => {
		expect(
			(await addSong({ raw: "가 나\n\n다", lyrics: "가 나\n\n다" })).status,
		).toBe(200);
	});
});

describe("3. 연주곡: 가사가 비었으면 원본도 비었다", () => {
	it("빈 가사는 원본이 비었을 때만", async () => {
		expect((await addSong({ raw: " \n\t", lyrics: "" })).status).toBe(200);
		const r = await addSong({ title: "노래", raw: "가사", lyrics: "" });
		expect(r.status).toBe(409);
		expect(r.body.detail).toMatch(/instrumental/);
	});
});

describe("4. 가수와 곡명이 같은 곡은 하나(대소문자 무시, 한글 포함)", () => {
	const pairs: [string, string, string, string][] = [
		["Tokki", "말랑", "tokki", "말랑"],
		["바위새", "Love", "바위새", "LOVE"],
		["Zoé", "Nimbo", "ZOÉ", "nimbo"],
		["가수", "곡", "가수", "곡"],
	];
	for (const [a1, t1, a2, t2] of pairs) {
		it(`${a1}-${t1}과 ${a2}-${t2}`, async () => {
			expect((await addSong({ artist: a1, title: t1 })).status).toBe(200);
			const r = await addSong({ artist: a2, title: t2, album: "다른 앨범" });
			expect(r.status).toBe(409);
			expect(r.body.detail).toMatch(/UNIQUE/);
		});
	}
	it("같은 가수의 다른 곡은 된다", async () => {
		await addSong({ title: "말랑" });
		expect((await addSong({ title: "말랑은" })).status).toBe(200);
	});
	it("열쇠는 문이 만든다. 앱이 보낸 열쇠는 받지 않는다", async () => {
		const s = await song();
		const r = await sql({
			name: "add_track",
			params: { ...s, title_key: "x" },
		});
		expect(r.status).toBe(400);
	});
	it("D1도 대문자가 든 열쇠를 막는다", async () => {
		expect(await directSong("Love", { title_key: "Love" })).toMatch(
			/track_title_key/,
		);
	});
});

describe("5. 길이, 출처, 판정, 칸의 종류", () => {
	for (const [ms, ok] of [
		[29999, false],
		[30000, true],
		[1800000, true],
		[1800001, false],
	] as const) {
		it(`길이 ${ms}`, async () => {
			const r = await addSong({ duration_ms: ms, mp3_ms: ms });
			expect(r.status).toBe(ok ? 200 : 409);
		});
	}
	it("출처는 애플이나 벅스", async () => {
		expect((await addSong({ source: "벅스" })).status).toBe(200);
		const r = await addSong({ title: "둘", source: "멜론" });
		expect(r.status).toBe(409);
		expect(r.body.detail).toMatch(/track_source/);
	});
	it("판정은 정해진 넷만", async () => {
		await addSong();
		expect(
			await direct(
				"INSERT INTO lyrics_edit (track_id, line_no, before, after, applied, verdict) VALUES (1, 1, 'a', 'b', 1, '아마')",
			),
		).toMatch(/lyrics_edit_verdict/);
	});
	it("STRICT: 숫자 칸에 글을 넣지 못한다", async () => {
		expect(await directSong("곡", { ms: "3분" })).toMatch(
			/cannot store|datatype/i,
		);
	});
	it("문도 숫자 칸에 글을 받지 않는다", async () => {
		expect((await addSong({ duration_ms: "3분" })).status).toBe(400);
	});
});

describe("5-1. 적은 길이와 mp3 길이는 1초 미만으로 다르다", () => {
	for (const [gap, ok] of [
		[0, true],
		[999, true],
		[-999, true],
		[1000, false],
		[-1000, false],
	] as const) {
		it(`${gap}ms 차이`, async () => {
			const r = await addSong({ duration_ms: 263000, mp3_ms: 263000 + gap });
			expect(r.status).toBe(ok ? 200 : 409);
			if (!ok) expect(r.body.detail).toMatch(/length_matches_mp3/);
		});
	}
	it("고쳐도 1초 규칙을 지킨다", async () => {
		await addSong();
		expect(
			await direct("UPDATE track SET duration_ms = duration_ms + 1000"),
		).toMatch(/length_matches_mp3/);
	});
	it("완성본은 태그 지문이 있어야 한다", async () => {
		await addSong();
		expect(await direct("UPDATE track SET mp3_done = 1")).toMatch(
			/done_has_tags/,
		);
	});
	it("완성본은 넣은 mp3와 소리 지문이 같아야 한다", async () => {
		await addSong();
		const r = await sql({
			name: "finish_mp3",
			params: {
				track_id: 1,
				mp3_key: "c".repeat(64),
				sound: "d".repeat(64),
				tags: "e".repeat(64),
			},
		});
		expect(r.body.results[0].changes).toBe(0);
	});
});

describe("6. 앨범아트는 JPEG나 PNG, 앨범은 하나", () => {
	it("그림이 아닌 파일은 올라가지 않는다", async () => {
		for (const bad of [
			new TextEncoder().encode("GIF89a......"),
			new TextEncoder().encode("<html>"),
		]) {
			const r = await put(bad);
			expect(r.status).toBe(415);
		}
	});
	it("형식은 내용으로 정한다", async () => {
		const a = await put(JPEG);
		const b = await put(PNG);
		const m = await put(MP3);
		expect([a.body.mime, b.body.mime, m.body.mime]).toEqual([
			"image/jpeg",
			"image/png",
			"audio/mpeg",
		]);
	});
	it("같은 이름과 같은 그림이면 앨범은 하나", async () => {
		await addSong({ title: "하나" });
		await addSong({ title: "둘" });
		const r = await sql({ name: "status" });
		expect(r.body.results[0].rows[0].albums).toBe(1);
	});
	it("이름이 같아도 그림이 다르면 다른 앨범", async () => {
		const png = await put(PNG);
		await addSong({ title: "하나" });
		await addSong({ title: "둘", art_key: png.key });
		const r = await sql({ name: "status" });
		expect(r.body.results[0].rows[0].albums).toBe(2);
	});
	it("D1도 R2에 없는 파일을 가리키는 앨범을 막는다", async () => {
		expect(
			await direct(
				"INSERT INTO album (album_id, title, art_key) VALUES (1, '앨범', ?1)",
				"b".repeat(64),
			),
		).toMatch(/FOREIGN KEY/);
	});
});

describe("7. 곡과 앨범, 고친 말의 관계", () => {
	it("곡은 앨범이 있어야 한다", async () => {
		const s = await song();
		const r = await sql({ name: "add_track", params: s }); // 앨범을 넣지 않았다
		expect(r.status).toBe(409);
	});
	it("곡이 있는 앨범은 지우지 못한다", async () => {
		await addSong();
		expect(await direct("DELETE FROM album")).toMatch(/FOREIGN KEY/);
	});
	it("곡을 지우면 그 곡의 고친 말도 지워진다", async () => {
		await addSong();
		await direct(
			"INSERT INTO lyrics_edit (track_id, line_no, before, after, applied) VALUES (1, 1, 'a', 'b', 1)",
		);
		await sql(
			{ name: "drop_track", params: { track_id: 1 } },
			{ name: "drop_orphan_albums" },
		);
		const left = await env.DB.prepare(
			"SELECT count(*) AS n FROM lyrics_edit",
		).first<{ n: number }>();
		expect(left?.n).toBe(0);
	});
	it("곡이 가리키는 파일은 지우지 못한다", async () => {
		await addSong();
		expect(await direct("DELETE FROM file")).toMatch(/FOREIGN KEY/);
	});
});

describe("8. 확인 도장: 표기를 고치면 지워진다", () => {
	const changes: [string, boolean][] = [
		["title = '말랑씩'", false],
		["artist = '토끼구름'", false],
		["duration_ms = 200000, mp3_ms = 200000", false],
		["source = '벅스'", false],
		["album_id = 2", false],
		["lyrics = '다른 가사'", true],
		["lyrics_made = 'x'", true],
		["title = title", true],
	];
	for (const [change, kept] of changes) {
		it(change, async () => {
			await addSong({ title: "하나" });
			await addSong({ title: "둘", album: "둘째" });
			await direct("DELETE FROM track WHERE track_id = 2");
			await sql({ name: "verify", params: { ids: [1] } });
			expect(await direct(`UPDATE track SET ${change}`)).toBeNull();
			const row = await env.DB.prepare("SELECT verified_at FROM track").first<{
				verified_at: string | null;
			}>();
			expect(row?.verified_at !== null).toBe(kept);
		});
	}
	it("고치면 updated_at이 바뀐다", async () => {
		await addSong();
		await direct("UPDATE track SET updated_at = '2000-01-01 00:00:00.000'");
		await direct("UPDATE track SET lyrics_made = 'x'");
		const row = await env.DB.prepare("SELECT updated_at FROM track").first<{
			updated_at: string;
		}>();
		expect(row?.updated_at).not.toBe("2000-01-01 00:00:00.000");
	});
	it("도장은 때여야 한다", async () => {
		await addSong();
		expect(await direct("UPDATE track SET verified_at = '어제'")).toMatch(
			/track_verified_at/,
		);
	});
	it("없는 번호가 섞이면 문이 아무것도 찍지 않는다", async () => {
		await addSong();
		const r = await sql({ name: "tracks_in", params: { ids: [1, 9] } });
		expect(r.body.results[0].rows).toEqual([{ track_id: 1 }]);
	});
});

describe("9. 번호: 1부터 빈틈없이, 빈 번호부터", () => {
	it("1, 2, 3", async () => {
		for (const t of ["하나", "둘", "셋"]) await addSong({ title: t, album: t });
		const rows = await env.DB.prepare(
			"SELECT track_id, album_id FROM track ORDER BY 1",
		).all();
		expect(rows.results).toEqual([
			{ track_id: 1, album_id: 1 },
			{ track_id: 2, album_id: 2 },
			{ track_id: 3, album_id: 3 },
		]);
	});
	it("지운 번호부터 다시 쓴다", async () => {
		for (const t of ["하나", "둘", "셋"]) await addSong({ title: t, album: t });
		await sql(
			{ name: "drop_track", params: { track_id: 2 } },
			{ name: "drop_orphan_albums" },
		);
		await addSong({ title: "넷", album: "넷" });
		const row = await env.DB.prepare(
			"SELECT track_id, album_id FROM track WHERE title = '넷'",
		).first();
		expect(row).toEqual({ track_id: 2, album_id: 2 });
	});
	it("실패한 곡은 번호를 남기지 않는다", async () => {
		await addSong({ title: "하나" });
		expect(
			(await addSong({ title: "짧음", album: "짧음", duration_ms: 1 })).status,
		).toBe(409);
		await addSong({ title: "둘", album: "둘" });
		const rows = await env.DB.prepare(
			"SELECT track_id, album_id FROM track ORDER BY 1",
		).all();
		expect(rows.results.map((r) => [r.track_id, r.album_id])).toEqual([
			[1, 1],
			[2, 2],
		]);
	});
	it("실패한 곡은 앨범도 남기지 않는다(한 묶음)", async () => {
		expect((await addSong({ duration_ms: 1 })).status).toBe(409);
		const n = await env.DB.prepare("SELECT count(*) AS n FROM album").first<{
			n: number;
		}>();
		expect(n?.n).toBe(0);
	});
	for (const number of ["NULL", "5", "1"]) {
		it(`다른 번호 ${number}는 막는다`, async () => {
			await addSong();
			const art = await fileRow(PNG);
			expect(
				await direct(
					`INSERT INTO album (album_id, title, art_key) VALUES (${number}, '다른', ?1)`,
					art,
				),
			).toMatch(/album_number|UNIQUE|PRIMARY/);
		});
	}
	it("번호를 나중에 바꾸지 않는다", async () => {
		await addSong();
		expect(await direct("UPDATE track SET track_id = 7")).toMatch(
			/track_number/,
		);
		expect(await direct("UPDATE album SET album_id = 7")).toMatch(
			/album_number/,
		);
	});
});

describe("10. 고치기는 한 문장", () => {
	it("길이와 mp3를 함께 바꾸면 1초 규칙을 지킨 채 바뀐다", async () => {
		await addSong();
		const s = await song();
		const other = await put(new Uint8Array([...MP3, 2]));
		const r = await sql({
			name: "change_track",
			params: {
				...s,
				track_id: 1,
				duration_ms: 200000,
				mp3_ms: 200400,
				mp3_key: other.key,
			},
		});
		expect(r.status).toBe(200);
		const row = await env.DB.prepare(
			"SELECT duration_ms, mp3_ms, mp3_key FROM track",
		).first();
		expect(row).toEqual({
			duration_ms: 200000,
			mp3_ms: 200400,
			mp3_key: other.key,
		});
	});
	it("mp3를 바꾸면 완성본이 아니다", async () => {
		await addSong();
		const s = await song();
		await direct(
			"UPDATE track SET mp3_done = 1, mp3_tags = ?1",
			"e".repeat(64),
		);
		const other = await put(new Uint8Array([...MP3, 3]));
		await sql({
			name: "change_track",
			params: { ...s, track_id: 1, mp3_key: other.key },
		});
		const row = await env.DB.prepare(
			"SELECT mp3_done, mp3_tags FROM track",
		).first();
		expect(row).toEqual({ mp3_done: 0, mp3_tags: null });
	});
	it("아무것도 바뀌지 않으면 고치지 않는다", async () => {
		await addSong();
		const s = await song();
		const r = await sql({
			name: "change_track",
			params: { ...s, track_id: 1 },
		});
		expect(r.body.results[0].changes).toBe(0);
	});
});

describe("9. D1이 막은 까닭은 정해 둔 이름으로만 돌려준다", () => {
	it("오류 원문 대신 종류와 이름만", async () => {
		const r = await addSong({ title: "둘", source: "멜론" });
		expect(r.status).toBe(409);
		expect(r.body.detail).toBe("CHECK: track_source");
	});
	it("유일 색인", async () => {
		await addSong({ artist: "Tokki", title: "말랑" });
		const r = await addSong({
			artist: "tokki",
			title: "말랑",
			album: "다른 앨범",
		});
		expect(r.body.detail).toBe("UNIQUE");
	});
	it("표에 있는 이름은 모두 목록에 있다", () => {
		const text = env.TEST_MIGRATIONS.flatMap((m) => m.queries).join("\n");
		const names = [
			...text.matchAll(/CONSTRAINT ([a-z_0-9]+)/g),
			...text.matchAll(/RAISE\(ABORT, '([a-z_]+):/g),
		].map((m) => m[1]);
		expect(names.length).toBeGreaterThan(20);
		for (const name of names) expect(REASONS).toContain(name);
	});
});
