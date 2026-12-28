import { applyD1Migrations } from "cloudflare:test";
import { env } from "cloudflare:workers";
import { beforeEach } from "vitest";

// 표를 먼저 만든다. 이 판의 시험 도구는 시험마다 저장소를 새로 주지 않으므로 시험 전에 비운다
await applyD1Migrations(env.DB, env.TEST_MIGRATIONS);

beforeEach(async () => {
	await env.DB.batch(
		["lyrics_edit", "lyrics_keep", "track", "album", "file"].map((t) =>
			env.DB.prepare(`DELETE FROM ${t}`),
		),
	);
	const listed = await env.FILES.list();
	if (listed.objects.length)
		await env.FILES.delete(listed.objects.map((o) => o.key));
});
