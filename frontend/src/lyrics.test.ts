import { describe, expect, it } from "vitest";
import { clock, pieces } from "./lyrics";

describe("pieces", () => {
	it("marks fixed words and keeps the rest", () => {
		expect(
			pieces("오늘은 왠지 기분이 안 좋아", [
				{ before: "않좋아", after: "안 좋아" },
			]),
		).toEqual([
			{ text: "오늘은 왠지 기분이 " },
			{ text: "안 좋아", was: "않좋아" },
		]);
	});

	it("handles several fixes in order", () => {
		const got = pieces("며칠 너를 만난 게", [
			{ before: "만난게", after: "만난 게" },
			{ before: "몇일", after: "며칠" },
		]);
		expect(got).toEqual([
			{ text: "며칠", was: "몇일" },
			{ text: " 너를 " },
			{ text: "만난 게", was: "만난게" },
		]);
	});

	it("leaves a line without fixes whole", () => {
		expect(pieces("창밖엔 비가 내리고", [])).toEqual([
			{ text: "창밖엔 비가 내리고" },
		]);
	});
});

describe("clock", () => {
	it("writes minutes and seconds", () => {
		expect(clock(263)).toBe("4:23");
		expect(clock(59.6)).toBe("1:00");
	});
});
