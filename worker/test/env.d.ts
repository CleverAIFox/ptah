declare namespace Cloudflare {
	interface GlobalProps {
		mainModule: typeof import("../src/index");
	}
	interface Env {
		DB: D1Database;
		FILES: R2Bucket;
		PTAH_API_KEY: string;
		PTAH_TEST: string;
		TEST_MIGRATIONS: import("cloudflare:test").D1Migration[];
	}
}
