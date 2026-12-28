import { cloudflareTest, readD1Migrations } from "@cloudflare/vitest-plugin";
import { defineConfig } from "vitest/config";

/** 시험용 열쇠. 진짜 열쇠가 아니다 */
export const TEST_KEY = "not-a-secret-test-key-aaaaaaaaaaaaaaaaaaaa";

export default defineConfig(async () => {
	const migrations = await readD1Migrations("./migrations");
	return {
		plugins: [
			cloudflareTest({
				wrangler: { configPath: "./wrangler.jsonc" },
				miniflare: {
					bindings: {
						TEST_MIGRATIONS: migrations,
						PTAH_API_KEY: TEST_KEY,
						PTAH_TEST: "1",
					},
				},
			}),
		],
		test: { setupFiles: ["./test/setup.ts"] },
	};
});
