import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";
import { brand } from "./brand.ts";

// 개발 중에는 /api를 ptah serve(127.0.0.1:8433)로 넘긴다.
// 서버는 PTAH_DEV_ORIGIN=http://localhost:5173 으로 켜야 이 주소의 쓰기 요청을 받는다.
export default defineConfig({
	plugins: [react(), brand()],
	server: {
		host: "127.0.0.1",
		proxy: { "/api": { target: "http://127.0.0.1:8433" } },
	},
});
