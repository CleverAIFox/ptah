import { describe, expect, it } from "vitest";
import { byName, clock, head, remember, shuffle } from "./order";

describe("글자 묶음", () => {
	it("된소리는 예사소리에, 영어는 대문자에, 숫자는 #에", () => {
		expect(["가", "까", "나", "따", "빠", "싸", "짜", "하"].map(head)).toEqual([
			"ㄱ",
			"ㄱ",
			"ㄴ",
			"ㄷ",
			"ㅂ",
			"ㅅ",
			"ㅈ",
			"ㅎ",
		]);
		expect(["apple", "Émile", "zebra", "1999", "!!", ""].map(head)).toEqual([
			"A",
			"E",
			"Z",
			"#",
			"#",
			"#",
		]);
	});
	it("관사를 건너뛰지 않는다", () => {
		expect(head("The Beatles")).toBe("T");
		expect(head("A Song")).toBe("A");
		expect(head("An Ode")).toBe("A");
	});
	it("앞의 기호는 건너뛴다", () => {
		expect(head("(여자)아이들")).toBe("ㅇ");
	});
	it("한글, 영어, # 차례", () => {
		const l = ["Zoo", "123", "하늘", "가을", "Apple", "까치"].sort(byName);
		expect(l).toEqual(["가을", "까치", "하늘", "Apple", "Zoo", "123"]);
	});
	it("분:초", () => {
		expect(clock(263)).toBe("4:23");
		expect(clock(59.7)).toBe("0:59");
	});
});

type S = { id: number; artist: string };
const make = (n: number, artists: number): S[] =>
	Array.from({ length: n }, (_, i) => ({
		id: i,
		artist: `가수${i % artists}`,
	}));

describe("셔플", () => {
	it("모든 곡이 한 번씩 나온다", () => {
		const l = make(101, 7);
		const r = shuffle(l);
		expect(r).toHaveLength(101);
		expect(new Set(r).size).toBe(101);
	});
	it("같은 가수가 붙지 않게 떨어뜨린다", () => {
		const l = make(60, 6);
		let next = 0;
		for (let k = 0; k < 20; k++) {
			const r = shuffle(l);
			for (let i = 0; i < r.length; i++)
				if (r[i].artist === r[(i + 1) % r.length].artist) next++;
		}
		// 마구 섞으면 20번에 약 200쌍이 붙는다
		expect(next).toBeLessThan(10);
	});
	it("첫 곡이 치우치지 않는다", () => {
		const l = make(5, 5);
		const seen = new Map<number, number>();
		for (let k = 0; k < 5000; k++) {
			const f = shuffle(l)[0].id;
			seen.set(f, (seen.get(f) ?? 0) + 1);
		}
		for (const s of l) expect(seen.get(s.id) ?? 0).toBeGreaterThan(800);
	});
	it("방금 들은 곡은 뒤로 간다", () => {
		const l = make(40, 40);
		const heard = l.slice(0, 10);
		let front = 0;
		// 50번이면 평균(1.28)이 1~2% 확률로 1.5를 넘어 CI가 흔들렸다. 같은 한계로 1,000번 본다
		const runs = 1000;
		for (let k = 0; k < runs; k++)
			front += shuffle(l, heard)
				.slice(0, 10)
				.filter((s) => heard.includes(s)).length;
		expect(front / runs).toBeLessThan(1.5); // 섞기만 하면 2.5곡쯤
	});
	it("지금 곡과 같은 가수로 시작하지 않는다", () => {
		const l = make(30, 3);
		for (let k = 0; k < 30; k++)
			expect(shuffle(l, [], l[0])[0].artist).not.toBe(l[0].artist);
	});
	it("들은 곡은 마지막 50곡만 기억한다", () => {
		let h: number[] = [];
		for (let i = 0; i < 80; i++) h = remember(h, i);
		h = remember(h, 40);
		expect(h).toHaveLength(50);
		expect(h.at(-1)).toBe(40);
		expect(h[0]).toBe(30);
	});
});
