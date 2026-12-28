/**
 * Ptah의 문. 앱 → 이 Worker → D1(표기, 가사), R2(mp3, 앨범아트). ADR-0011.
 *
 * - 모든 주소가 `Authorization: Bearer <ptah-api-key>`를 요구한다. 틀리면 빈 401만 준다.
 * - SQL은 catalogue.ts에 있는 것만 돈다. 값은 check.ts가 먼저 본다.
 * - 파일 이름은 내용의 sha256이다. R2가 받은 내용을 그 지문으로 확인하고, 덮어쓰지 않는다.
 *   R2에 먼저 올리고 확인한 뒤 D1에 적는다.
 * - 아무 곡도 가리키지 않게 된 파일은 7일 뒤에 지운다(D1을 7일 안으로 되돌려도 파일이 있게).
 */

import { prepare, Refused, type Step } from "./check";
import { BLOCK_BYTES, cleanup, sniff, WARN_BYTES } from "./files";
import { reason } from "./reason";

const MAX_STEPS = 200;

export interface Env {
	DB: D1Database;
	FILES: R2Bucket;
	PTAH_API_KEY?: string;
	/** 로컬 시험에서만 "1". 진짜 Worker에는 없다 */
	PTAH_TEST?: string;
}

const HEX64 = /^[0-9a-f]{64}$/;
const USED =
	"SELECT coalesce(sum(size), 0) AS bytes, count(*) AS files FROM file";

function json(body: unknown, status = 200): Response {
	return new Response(JSON.stringify(body), {
		status,
		headers: { "Content-Type": "application/json; charset=utf-8" },
	});
}

async function digest(text: string): Promise<ArrayBuffer> {
	return crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
}

/** 열쇠를 시간 차 없이 견준다. 길이가 달라도 같은 시간이 들게 지문끼리 본다 */
async function allowed(request: Request, env: Env): Promise<boolean> {
	const want = env.PTAH_API_KEY;
	const got = request.headers.get("Authorization");
	if (!want || want.length < 32 || !got?.startsWith("Bearer ")) return false;
	const [a, b] = await Promise.all([digest(got.slice(7)), digest(want)]);
	return crypto.subtle.timingSafeEqual(a, b);
}

async function runSql(request: Request, env: Env): Promise<Response> {
	let steps: Step[];
	try {
		const body = (await request.json()) as { steps?: Step[] };
		steps = body.steps ?? [];
		if (
			!Array.isArray(steps) ||
			steps.length === 0 ||
			steps.length > MAX_STEPS
		) {
			return json(
				{ error: "refused", detail: "문장 목록이 없거나 너무 깁니다" },
				400,
			);
		}
	} catch {
		return json({ error: "refused", detail: "JSON이 아닙니다" }, 400);
	}
	let prepared: ReturnType<typeof prepare>[];
	try {
		prepared = steps.map(prepare);
	} catch (e) {
		if (e instanceof Refused)
			return json({ error: "refused", detail: e.message }, 400);
		throw e;
	}
	try {
		// 묶음 하나는 SQLite 트랜잭션 하나다. 하나가 실패하면 아무것도 바뀌지 않는다
		const results = await env.DB.batch(
			prepared.map((p) => env.DB.prepare(p.sql).bind(...p.args)),
		);
		return json({
			results: results.map((r) => ({
				rows: r.results ?? [],
				changes: r.meta?.changes ?? 0,
			})),
		});
	} catch (e) {
		return json({ error: "db", detail: reason(e) }, 409);
	}
}

async function used(env: Env): Promise<{ bytes: number; files: number }> {
	const row = await env.DB.prepare(USED).first<{
		bytes: number;
		files: number;
	}>();
	return row ?? { bytes: 0, files: 0 };
}

async function putFile(
	request: Request,
	env: Env,
	key: string,
): Promise<Response> {
	const known = await env.DB.prepare(
		"SELECT file_key, size, mime FROM file WHERE file_key = ?1",
	)
		.bind(key)
		.first();
	if (known) return json({ ...known, existed: true });
	const size = Number(request.headers.get("Content-Length"));
	if (!Number.isSafeInteger(size) || size <= 0 || !request.body) {
		return json(
			{ error: "refused", detail: "Content-Length가 있는 내용이 필요합니다" },
			411,
		);
	}
	const now = await used(env);
	if (
		now.bytes + size > BLOCK_BYTES &&
		request.headers.get("X-Ptah-Over") !== "yes"
	) {
		return json({ error: "over", bytes: now.bytes, block: BLOCK_BYTES }, 409);
	}
	let created = false;
	try {
		const put = await env.FILES.put(key, request.body, {
			sha256: key, // 받은 내용이 이 지문이 아니면 R2가 거부한다
			onlyIf: new Headers({ "If-None-Match": "*" }), // 같은 이름을 덮어쓰지 않는다
		});
		created = put !== null;
	} catch (e) {
		// 지문이 다른 내용이거나 R2 오류다. 원문은 기록에만 남긴다
		console.error("R2가 거부함:", e instanceof Error ? e.message : String(e));
		return json(
			{
				error: "broken",
				detail: "R2가 받지 않았습니다(지문이 다르거나 R2 오류)",
			},
			400,
		);
	}
	const head = await env.FILES.get(key, { range: { offset: 0, length: 16 } });
	if (!head)
		return json(
			{ error: "broken", detail: "올린 파일을 다시 찾지 못했습니다" },
			500,
		);
	const mime = sniff(new Uint8Array(await head.arrayBuffer()));
	if (!mime) {
		if (created) await env.FILES.delete(key);
		return json({ error: "refused", detail: "mp3, JPEG, PNG가 아닙니다" }, 415);
	}
	// R2에 있는 것을 확인한 뒤에 D1에 적는다
	await env.DB.prepare(
		"INSERT OR IGNORE INTO file (file_key, size, mime) VALUES (?1, ?2, ?3)",
	)
		.bind(key, head.size, mime)
		.run();
	return json({ file_key: key, size: head.size, mime, existed: false });
}

async function getFile(env: Env, key: string): Promise<Response> {
	const row = await env.DB.prepare("SELECT mime FROM file WHERE file_key = ?1")
		.bind(key)
		.first<{ mime: string }>();
	const object = row && (await env.FILES.get(key));
	if (!row || !object) return json({ error: "missing" }, 404);
	return new Response(object.body, {
		headers: {
			"Content-Type": row.mime,
			"Content-Length": String(object.size),
			ETag: object.httpEtag,
		},
	});
}

async function resetForTests(env: Env): Promise<Response> {
	await env.DB.batch(
		["lyrics_edit", "lyrics_keep", "track", "album", "file"].map((t) =>
			env.DB.prepare(`DELETE FROM ${t}`),
		),
	);
	let listed: R2Objects;
	do {
		listed = await env.FILES.list({ limit: 1000 });
		if (listed.objects.length)
			await env.FILES.delete(listed.objects.map((o) => o.key));
	} while (listed.truncated);
	return json({ ok: true });
}

export default {
	async fetch(request: Request, env: Env): Promise<Response> {
		if (!(await allowed(request, env)))
			return new Response(null, { status: 401 });
		const url = new URL(request.url);
		const path = url.pathname;
		const file = path.match(/^\/files\/([^/]+)$/);
		if (path === "/sql" && request.method === "POST")
			return runSql(request, env);
		if (file) {
			const key = file[1];
			if (!HEX64.test(key))
				return json(
					{ error: "refused", detail: "sha256 이름이 아닙니다" },
					400,
				);
			if (request.method === "PUT") return putFile(request, env, key);
			if (request.method === "GET") return getFile(env, key);
		}
		if (path === "/usage" && request.method === "GET") {
			return json({
				...(await used(env)),
				warn: WARN_BYTES,
				block: BLOCK_BYTES,
			});
		}
		if (path === "/cleanup" && request.method === "POST")
			return json(await cleanup(env));
		if (
			path === "/test/reset" &&
			request.method === "POST" &&
			env.PTAH_TEST === "1"
		) {
			return resetForTests(env);
		}
		return json({ error: "missing" }, 404);
	},
} satisfies ExportedHandler<Env>;
