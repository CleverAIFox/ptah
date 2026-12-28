// @vitest-environment jsdom
// 화면 시험. 곡은 모두 지어낸 것이다(노래 0001, 가수 07). 진짜 곡, 가사, 앨범아트는 쓰지 않는다.
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "@/App";
import {
	api,
	type Job,
	Offline,
	type Plan,
	type Planned,
	type Song,
} from "@/api";
import { SidebarProvider } from "@/components/ui/sidebar";
import { Said } from "@/parts";
import { Add } from "./AddSong";
import { Library } from "./Songs";
import { Working } from "./Working";

afterEach(() => {
	vi.restoreAllMocks();
});

/** 지어낸 곡 n개. */
function fake(n: number): Song[] {
	return Array.from({ length: n }, (_, i) => ({
		id: i + 1,
		title: `노래 ${String(i + 1).padStart(4, "0")}`,
		artist: `가수 ${String((i % 12) + 1).padStart(2, "0")}`,
		album: `앨범 ${String((i % 90) + 1).padStart(3, "0")}`,
		seconds: 180 + (i % 120),
		art: `/api/art/${(i % 90) + 1}`,
		done: i % 3 !== 0,
	}));
}

function frame(children: ReactNode) {
	return render(<SidebarProvider>{children}</SidebarProvider>);
}

describe("표지로 보기", () => {
	it("1,004곡을 그려도 앨범아트는 보일 때만 받고, 화면 밖 칸은 그리지 않는다", () => {
		const songs = fake(1004);
		frame(
			<Library
				songs={songs}
				status={null}
				q=""
				setQ={() => {}}
				onAdd={() => {}}
				onChanged={() => {}}
				onStarted={() => {}}
				look="grid"
			/>,
		);
		const cells = document.querySelectorAll('[data-cell="cover"]');
		expect(cells).toHaveLength(1004);
		for (const cell of cells) {
			expect(cell.className).toContain("[content-visibility:auto]");
			expect(cell.className).toContain("[contain-intrinsic-size:auto_210px]");
		}
		const images = document.querySelectorAll("img");
		expect(images).toHaveLength(1004);
		for (const img of images) expect(img.getAttribute("loading")).toBe("lazy");
	});

	it("목록으로 볼 때도 앨범아트는 보일 때만 받는다", () => {
		frame(
			<Library
				songs={fake(50)}
				status={null}
				q=""
				setQ={() => {}}
				onAdd={() => {}}
				onChanged={() => {}}
				onStarted={() => {}}
			/>,
		);
		const images = document.querySelectorAll("img");
		expect(images).toHaveLength(50);
		for (const img of images) expect(img.getAttribute("loading")).toBe("lazy");
	});
});

function planned(key: string, problems: string[]): Planned {
	return {
		key,
		title: `노래 ${key}`,
		artist: "가수 07",
		album: "앨범 001",
		length: "3:41",
		source: "애플",
		mp3: problems.length ? null : `${key}.mp3`,
		lyrics: `${key}.txt`,
		art: null,
		mp3Seconds: problems.length ? null : 221,
		exists: false,
		problems,
	};
}

function plan(songs: Planned[]): Plan {
	return {
		version: 3,
		songs,
		files: [{ id: "f1", name: "남는 파일.mp3", kind: "mp3", unused: true }],
		refused: [{ name: "소리.wav", why: "mp3, txt, jpg, png만 받아요" }],
	};
}

function insertButton(name: RegExp) {
	return screen.getByRole("button", { name });
}

describe("노래 넣기 대조", () => {
	it("안 맞는 곡이 있으면 넣기 단추를 잠그고 까닭을 보인다", async () => {
		vi.spyOn(api, "plan").mockResolvedValue(
			plan([planned("0002", []), planned("0001", ["mp3가 없어요"])]),
		);
		frame(<Add onStarted={() => {}} onBack={() => {}} />);
		expect(
			await screen.findByText("1곡이 안 맞아요. 아직 넣지 않았어요"),
		).toBeTruthy();
		expect(screen.getByText("mp3가 없어요")).toBeTruthy();
		expect(insertButton(/2곡 넣기/).hasAttribute("disabled")).toBe(true);
		// 안 맞는 곡이 위로 온다
		const rows = screen.getAllByRole("row").slice(1);
		expect(rows[0].textContent).toContain("노래 0001");
		// 짝이 없는 파일과 받지 않은 파일을 이름으로 보인다
		expect(screen.getByText("남는 파일.mp3")).toBeTruthy();
		expect(screen.getByText("소리.wav")).toBeTruthy();
		expect(screen.getByText("mp3, txt, jpg, png만 받아요")).toBeTruthy();
	});

	it("모두 맞으면 넣기 단추가 풀린다", async () => {
		vi.spyOn(api, "plan").mockResolvedValue(
			plan([planned("0001", []), planned("0002", [])]),
		);
		frame(<Add onStarted={() => {}} onBack={() => {}} />);
		expect(await screen.findByText("모두 맞아요")).toBeTruthy();
		expect(insertButton(/2곡 넣기/).hasAttribute("disabled")).toBe(false);
	});
});

describe("인터넷이 끊겼을 때", () => {
	it("빈 보관함 대신 알리고, 다시 해 보기로 다시 읽는다", async () => {
		const songs = vi
			.spyOn(api, "songs")
			.mockRejectedValueOnce(new Offline())
			.mockResolvedValue(fake(3));
		vi.spyOn(api, "status")
			.mockRejectedValueOnce(new Offline())
			.mockResolvedValue({
				songs: 3,
				albums: 3,
				artists: 3,
				seconds: 600,
				review: 0,
				unverified: 0,
				unpolished: 0,
				usage: { bytes: 1e9, warn: 9e9, block: 9.8e9 },
			});
		vi.spyOn(api, "job").mockResolvedValue(null);
		vi.spyOn(api, "inApp").mockResolvedValue({ app: false });
		vi.spyOn(api, "song").mockRejectedValue(new Offline());
		render(<App />);
		expect(await screen.findByText("인터넷에 연결되지 않았어요")).toBeTruthy();
		expect(screen.queryByText("아직 노래가 없어요")).toBeNull();
		vi.spyOn(api, "song").mockResolvedValue({
			...fake(1)[0],
			lyrics: "지어낸 가사",
			raw: "지어낸 가사",
			verified: true,
			source: "애플",
		});
		fireEvent.click(screen.getByRole("button", { name: "다시 해 보기" }));
		await waitFor(() =>
			expect(screen.getAllByText("노래 0001").length).toBeGreaterThan(0),
		);
		expect(songs).toHaveBeenCalledTimes(2);
	});
});

describe("진행 상황", () => {
	const job: Job = {
		command: "lyrics",
		code: null,
		stage: "가사 다듬는 중",
		current: "노래 0003",
		done: 3,
		total: 8,
		problems: [],
	};

	it("막대, 지금 곡, 3/8, 멈추기를 보인다", () => {
		const stop = vi.fn(async () => {});
		render(<Working job={job} onStop={stop} onClose={() => {}} />);
		expect(screen.getByText("3/8")).toBeTruthy();
		expect(screen.getByText("노래 0003")).toBeTruthy();
		expect(screen.getByText("가사 다듬는 중")).toBeTruthy();
		// 화면 읽기 프로그램이 무슨 일의 막대인지 알게 한다
		expect(
			screen.getByRole("progressbar", { name: "가사 다듬기" }),
		).toBeTruthy();
		fireEvent.click(screen.getByRole("button", { name: "멈추기" }));
		expect(stop).toHaveBeenCalledOnce();
	});

	it("끝나면 결과를 글로 보이고 닫기를 둔다", () => {
		render(
			<Working
				job={{ ...job, code: 0, done: 8, current: "" }}
				onStop={async () => {}}
				onClose={() => {}}
			/>,
		);
		expect(screen.getByText("가사를 다 다듬었어요")).toBeTruthy();
		expect(screen.getByRole("button", { name: "닫기" })).toBeTruthy();
	});
});

describe("서버가 보낸 말", () => {
	it("백틱은 보이지 않고 그 부분을 고정폭으로 보인다", () => {
		const { container } = render(
			<Said text="mp3가 없어요. 파일 이름은 `가수-곡명.mp3`예요" />,
		);
		expect(container.textContent).toBe(
			"mp3가 없어요. 파일 이름은 가수-곡명.mp3예요",
		);
		expect(container.querySelector("code")?.textContent).toBe("가수-곡명.mp3");
	});

	it("백틱 짝이 맞지 않으면 글을 그대로 둔다", () => {
		const { container } = render(<Said text="a`b" />);
		expect(container.textContent).toBe("a`b");
	});
});
