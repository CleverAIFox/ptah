/// <reference types="vitest/config" />
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";
import { brand } from "./brand.ts";

// 개발 중에는 /api를 ptah serve(127.0.0.1:8433)로 넘긴다.
// 서버는 PTAH_DEV_ORIGIN=http://localhost:5173 으로 켜야 이 주소의 쓰기 요청을 받는다.
export default defineConfig({
	plugins: [react(), tailwindcss(), brand()],
	resolve: { alias: { "@": new URL("./src", import.meta.url).pathname } },
	server: {
		host: "127.0.0.1",
		proxy: { "/api": { target: "http://127.0.0.1:8433" } },
	},
	// 대비 시험이 index.css의 글을 그대로 읽는다(?raw)
	test: {
		setupFiles: ["./src/test-setup.ts"],
		css: { include: [/index\.css/] },
	},
});
