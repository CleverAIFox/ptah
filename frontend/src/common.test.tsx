// @vitest-environment jsdom
// 그림 주소 거르기 시험.
import { describe, expect, it } from "vitest";
import { coverSrc } from "./common";

describe("coverSrc", () => {
	it("이 서버의 앨범아트와 고른 파일만 쓴다", () => {
		expect(coverSrc("/api/art/3?v=abc")).toBe(
			`${window.location.origin}/api/art/3?v=abc`,
		);
		expect(coverSrc("blob:http://127.0.0.1:8433/x")).toBe(
			"blob:http://127.0.0.1:8433/x",
		);
		expect(coverSrc("//example.com/api/art/1")).toBe("");
		expect(coverSrc("javascript:alert(1)")).toBe("");
		expect(coverSrc("https://example.com/a.jpg")).toBe("");
	});
});
