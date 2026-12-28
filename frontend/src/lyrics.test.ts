import { describe, expect, it } from "vitest";
import { bare, clock, gb, hours, seconds, topArtists, working } from "./lyrics";

describe("clock and seconds", () => {
	it("writes and reads minutes and seconds", () => {
		expect(clock(263)).toBe("4:23");
		expect(clock(59.6)).toBe("1:00");
		expect(seconds("4:23")).toBe(263);
		expect(seconds("4:3")).toBeNull();
		expect(seconds("4:60")).toBeNull();
	});
});

describe("hours", () => {
	it("leaves out zero hours", () => {
		expect(hours(59 * 60)).toBe("59분");
		expect(hours(6 * 3600 + 12 * 60 + 5)).toBe("6시간 12분");
	});
});

describe("bare", () => {
	it("ignores spaces and case", () => {
		expect(bare("Big Bang")).toBe(bare("bigbang"));
		expect(bare("그 남잔 말야")).toBe("그남잔말야");
	});
});

describe("topArtists", () => {
	it("counts and breaks ties by name", () => {
		expect(topArtists(["나", "가", "나", "다", "가", "나"], 2)).toEqual([
			["나", 3],
			["가", 2],
		]);
	});
});

describe("working", () => {
	it("says what is going on in plain words", () => {
		expect(working("lyrics", 3, 100)).toBe("가사를 다듬고 있어요 (3/100)");
		expect(working("mp3", 0, null)).toBe("mp3를 만들고 있어요");
	});
});

describe("gb", () => {
	it("writes one decimal place", () => {
		expect(gb(9.8e9)).toBe("9.8GB");
		expect(gb(9_049_999_999)).toBe("9.0GB");
	});
});
