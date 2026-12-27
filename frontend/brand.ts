// 로고는 저장소에 두지 않는다. 화면을 만들 때 aind의 고정 커밋에서 받아 dist/brand에 넣는다.
// 받은 파일은 지문이 맞을 때만 쓴다. 한 번 받으면 node_modules/.cache에 두어 인터넷 없이도 다시 만든다.
import { createHash } from "node:crypto";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { join } from "node:path";
import type { Plugin } from "vite";

/** aind v0.9.0 태그의 커밋. 태그가 옮겨져도 같은 파일을 받는다. */
const COMMIT = "32591c7639c9723e81637536dfadfa893aab1df6";
const BASE = `https://raw.githubusercontent.com/CleverAIFox/aind/${COMMIT}/brand`;

/** 화면에 둘 이름, aind 안의 경로, sha256 */
export const FILES: [string, string, string][] = [
	[
		"ptah-light.svg",
		"logo/ptah-light.svg",
		"dc11870adccc7b2a9dcb09e43947d9e1014f7bb6b4f370b4406288eaf4363dbc",
	],
	[
		"ptah-dark.svg",
		"logo/ptah-dark.svg",
		"e88a4b72892b71401574cade468ff30a86601c7169a612bf0f2b1170be24cc2c",
	],
	[
		"ptah-favicon.ico",
		"icon/ptah-favicon.ico",
		"d9b0620f68c816345181c52659e27aae8ba7db9582143707409baafeb9ace810",
	],
	[
		"ptah-512.png",
		"icon/ptah-512.png",
		"db7bec7626d58081052decdd1c9e6e0489b69925877385acb8b32f5274428ea3",
	],
];

const CACHE = join(import.meta.dirname, "node_modules", ".cache", "ptah-brand");

function sha256(data: Uint8Array): string {
	return createHash("sha256").update(data).digest("hex");
}

/** 지문이 맞는 파일을 준다. 없거나 다르면 받고, 받은 것도 다르면 멈춘다. */
export async function brandFile(name: string): Promise<Uint8Array> {
	const found = FILES.find(([n]) => n === name);
	if (!found) throw new Error(`없는 로고 파일: ${name}`);
	const [, path, want] = found;
	const cached = join(CACHE, name);
	try {
		const data = new Uint8Array(await readFile(cached));
		if (sha256(data) === want) return data;
	} catch {
		// 아직 받지 않았다
	}
	const response = await fetch(`${BASE}/${path}`);
	if (!response.ok)
		throw new Error(`로고를 받지 못했습니다(${response.status}): ${path}`);
	const data = new Uint8Array(await response.arrayBuffer());
	if (sha256(data) !== want) throw new Error(`로고의 지문이 다릅니다: ${path}`);
	await mkdir(CACHE, { recursive: true });
	await writeFile(cached, data);
	return data;
}

/** 만들 때는 dist/brand로 내보내고, 개발 서버에서는 /brand/로 준다. */
export function brand(): Plugin {
	return {
		name: "ptah-brand",
		async generateBundle() {
			for (const [name] of FILES) {
				this.emitFile({
					type: "asset",
					fileName: `brand/${name}`,
					source: await brandFile(name),
				});
			}
		},
		configureServer(server) {
			server.middlewares.use(async (req, res, next) => {
				const name = req.url?.match(/^\/brand\/([\w.-]+)$/)?.[1];
				if (!name || !FILES.some(([n]) => n === name)) return next();
				res.setHeader(
					"Content-Type",
					name.endsWith(".svg") ? "image/svg+xml" : "application/octet-stream",
				);
				res.end(await brandFile(name));
			});
		},
	};
}
