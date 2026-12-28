/** 파일(R2)과 그 기록(D1 file 표)에 관한 것. index.ts는 Worker 입구만 내보낸다. */

import type { Env } from "./index";

/** 넘기면 막는 R2 사용량. 무료 10GB보다 조금 아래(사용자 결정) */
export const BLOCK_BYTES = 9.8e9;
/** 넘기면 앱이 알리는 사용량 */
export const WARN_BYTES = 9e9;
const KEEP_DAYS = 7;

const NOW = "strftime('%Y-%m-%d %H:%M:%f', 'now')";
const REFERENCED = `(EXISTS (SELECT 1 FROM album a WHERE a.art_key = file.file_key)
  OR EXISTS (SELECT 1 FROM track t WHERE t.mp3_key = file.file_key))`;

/** 내용의 앞 몇 바이트로 형식을 가린다. 이름이나 보낸 쪽 말을 믿지 않는다 */
export function sniff(head: Uint8Array): string | null {
	const at = (bytes: number[]) => bytes.every((b, i) => head[i] === b);
	if (at([0xff, 0xd8, 0xff])) return "image/jpeg";
	if (at([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])) return "image/png";
	if (at([0x49, 0x44, 0x33])) return "audio/mpeg"; // ID3
	if (head[0] === 0xff && head.length > 1 && (head[1] & 0xe0) === 0xe0)
		return "audio/mpeg"; // 프레임 동기
	return null;
}

/** 아무 곡도 가리키지 않게 된 파일에 때를 적고, 7일이 지난 것을 지운다. 앱이 켜질 때 부른다 */
export async function cleanup(
	env: Env,
): Promise<{ marked: number; revived: number; deleted: number }> {
	const [marked, revived] = await env.DB.batch([
		env.DB.prepare(
			`UPDATE file SET unused_since = ${NOW} WHERE unused_since IS NULL AND NOT ${REFERENCED}`,
		),
		env.DB.prepare(
			`UPDATE file SET unused_since = NULL WHERE unused_since IS NOT NULL AND ${REFERENCED}`,
		),
	]);
	const old = await env.DB.prepare(
		`SELECT file_key FROM file WHERE unused_since < datetime('now', '-${KEEP_DAYS} days')
		 AND NOT ${REFERENCED} LIMIT 1000`,
	).all<{ file_key: string }>();
	const keys = old.results.map((r) => r.file_key);
	if (keys.length) {
		await env.FILES.delete(keys);
		await env.DB.prepare(
			`DELETE FROM file WHERE file_key IN (SELECT value FROM json_each(?1)) AND NOT ${REFERENCED}`,
		)
			.bind(JSON.stringify(keys))
			.run();
	}
	return {
		marked: marked.meta.changes,
		revived: revived.meta.changes,
		deleted: keys.length,
	};
}
