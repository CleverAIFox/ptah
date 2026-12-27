import { describe, expect, it } from "vitest";
import { Outbox } from "./outbox";

const word = (before: string, right: boolean) => ({
	before,
	after: `${before}!`,
	line: "",
	where: "",
	right,
});

describe("Outbox", () => {
	it("보내기에 실패하면 답을 그대로 들고 있다", async () => {
		const box = new Outbox();
		box.add(word("웬지", false));
		const busy = async () => {
			throw new Error("다른 작업이 아직 돌고 있습니다");
		};
		await expect(box.send(busy, async () => null)).rejects.toThrow();
		expect(box.size).toBe(1);
		const sent: unknown[] = [];
		const ok = async (a: unknown[]) => {
			sent.push(...a);
			return "undo";
		};
		expect(await box.send(ok, async () => null)).toBe("undo");
		expect(sent).toHaveLength(1);
		expect(box.size).toBe(0);
	});

	it("보내는 동안 더 받은 답은 다음에 보낸다", async () => {
		const box = new Outbox();
		box.add(word("a", true));
		let first = true;
		const post = async (a: unknown[]) => {
			if (first) {
				first = false;
				box.add(word("b", true));
			}
			return a.length ? null : null;
		};
		await box.send(post, async () => null);
		expect(box.size).toBe(1);
	});

	it("도장만 찍었으면 끝까지 돌리기를 한 번 부른다. 실패하면 다음에 다시 부른다", async () => {
		const box = new Outbox();
		box.stamp();
		let calls = 0;
		const finish = async () => {
			calls += 1;
			if (calls === 1) throw new Error("409");
			return "finish";
		};
		await expect(box.send(async () => null, finish)).rejects.toThrow();
		expect(await box.send(async () => null, finish)).toBe("finish");
		expect(await box.send(async () => null, finish)).toBe(null);
		expect(calls).toBe(2);
	});
});
