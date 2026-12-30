// @vitest-environment jsdom
// 화면 시험. 서버는 가짜(fetch)이고 지어낸 곡만 쓴다.
import {
	fireEvent,
	render,
	screen,
	waitFor,
	within,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import type { Plan, Song, Status } from "./api";

const song = (
	id: number,
	title: string,
	artist: string,
	album = "앨범",
): Song => ({
	id,
	title,
	artist,
	album,
	albumId: id,
	seconds: 200,
	art: `/api/art/${id}?v=x`,
	verified: true,
});
const SONGS = [
	song(1, "가을 편지", "갑가수"),
	song(2, "까치", "을가수"),
	song(3, "The Road", "병가수"),
	song(4, "1999", "갑가수"),
];
const READY: Status = {
	state: "ready",
	text: "",
	done: 0,
	songs: 4,
	albums: 4,
	artists: 3,
	seconds: 800,
	review: 0,
	usage: { bytes: 1, files: 4, warn: 19e9, block: 19.9e9 },
	db: { bytes: 1, warn: 18e9 },
	backup: { pending: false, last: null, warn: null },
	undo: null,
	pending: [],
};
const EMPTY_PLAN: Plan = { version: 1, songs: [], files: [], refused: [] };

let status: Status;
let songs: Song[] = SONGS;
let calls: { path: string; body: unknown }[];
let plan: Plan;
let jobs: unknown[] = [];

function serve() {
	vi.stubGlobal(
		"fetch",
		vi.fn(async (path: string, init?: RequestInit) => {
			const body = init?.body ? JSON.parse(String(init.body)) : undefined;
			calls.push({ path, body });
			const json = (v: unknown, s = 200) =>
				new Response(JSON.stringify(v), { status: s });
			if (path === "/api/status") return json(status);
			if (path === "/api/songs") return json(songs);
			if (path === "/api/edit/mp3") return json(null);
			if (path === "/api/edit/mp3/pick")
				return json({
					name: "새 녹음.mp3",
					seconds: 200,
					quality: "192kbps예요",
					rate: "48kHz로 맞춰요",
				});
			if (path === "/api/edit") return json({ command: "수정" });
			if (path === "/api/playlists")
				return json([{ id: 9, name: "출근길", tracks: [2] }]);
			if (path === "/api/jobs/current")
				return json(jobs.length > 1 ? jobs.shift() : (jobs[0] ?? null));
			if (path === "/api/app") return json({ app: false });
			if (path.startsWith("/api/songs/"))
				return json({
					...SONGS[0],
					lyrics: "첫 줄",
					source: "애플",
					edits: [],
				});
			if (path === "/api/delete") return json({ undo: 1 });
			if (path.startsWith("/api/ingest")) return json(plan);
			return json({});
		}),
	);
}

beforeEach(() => {
	status = READY;
	songs = SONGS;
	calls = [];
	plan = EMPTY_PLAN;
	jobs = [];
	serve();
});

describe("보관함이 열리기 전", () => {
	it("연결 안 됨은 빈 보관함처럼 보이지 않는다", async () => {
		status = { state: "offline", text: "인터넷에 연결되지 않았어요", done: 0 };
		render(<App />);
		expect(await screen.findByText("인터넷에 연결되지 않았어요")).toBeTruthy();
		expect(
			screen.getByText("곡은 그대로 있어요. 연결되면 다시 보여요."),
		).toBeTruthy();
		expect(screen.queryByText("보관함이 비어 있어요")).toBeNull();
		fireEvent.click(screen.getByText("다시 연결"));
		await waitFor(() =>
			expect(calls.some((c) => c.path === "/api/reopen")).toBe(true),
		);
	});
	it("깨우는 중에는 진행을 보인다", async () => {
		status = { state: "waking", text: "보관함을 깨우는 중이에요", done: 0.4 };
		render(<App />);
		expect(await screen.findByText("보관함을 깨우는 중이에요")).toBeTruthy();
		expect(screen.getByRole("progressbar")).toBeTruthy();
	});
});

describe("보관함", () => {
	it("ㄱ~ㅎ, A~Z, # 차례로 묶고 오른쪽에 색인을 둔다", async () => {
		render(<App />);
		await screen.findByText("가을 편지");
		const nav = screen.getByRole("navigation", { name: "글자로 이동" });
		expect(
			within(nav)
				.getAllByRole("button")
				.map((b) => b.textContent),
		).toEqual(["ㄱ", "T", "#"]);
		const rows = screen.getAllByRole("rowgroup").slice(1);
		expect(rows.map((r) => r.getAttribute("data-head"))).toEqual([
			"ㄱ",
			"T",
			"#",
		]);
	});
	it("⌘로 여러 곡을 고르고, 삭제는 한 번만 묻는다", async () => {
		render(<App />);
		fireEvent.click(await screen.findByText("가을 편지"));
		fireEvent.click(screen.getByText("까치"), { metaKey: true });
		expect(await screen.findByText("2곡 선택")).toBeTruthy();
		const side = screen.getByRole("complementary", { name: "고른 노래들" });
		fireEvent.click(within(side).getByText("삭제"));
		expect(await screen.findByText("2곡을 삭제할까요?")).toBeTruthy();
		fireEvent.click(within(screen.getByRole("dialog")).getByText("삭제"));
		await waitFor(() =>
			expect(calls.find((c) => c.path === "/api/delete")?.body).toEqual({
				ids: [1, 2],
			}),
		);
		expect(await screen.findByText("2곡을 삭제했어요")).toBeTruthy();
		fireEvent.click(screen.getByText("되돌리기"));
		// 알림이 말한 그 삭제의 번호를 보낸다(마지막 것이 아니라)
		await waitFor(() =>
			expect(calls.find((c) => c.path === "/api/undo")?.body).toEqual({
				id: 1,
			}),
		);
	});
	it("일이 끝난 알림에는 되돌리기를 붙이지 않는다", async () => {
		const job = {
			command: "수정",
			step: 0,
			stage: "",
			current: "",
			done: 0,
			total: 1,
			problems: [],
			message: "",
			left: [],
		};
		jobs = [
			{ ...job, code: null },
			{ ...job, code: 0, message: "수정했어요" },
		];
		render(<App />);
		expect((await screen.findAllByText("수정했어요")).length).toBeGreaterThan(
			0,
		);
		expect(screen.queryByText("되돌리기")).toBeNull();
	});
	it("⌘Z는 보이는 되돌리기의 번호를 보낸다", async () => {
		status = { ...READY, undo: { id: 7, kind: "수정", songs: 2 } };
		render(<App />);
		await screen.findByText("가을 편지");
		fireEvent.keyDown(document.body, { key: "z", metaKey: true });
		await waitFor(() =>
			expect(calls.find((c) => c.path === "/api/undo")?.body).toEqual({
				id: 7,
			}),
		);
	});
	it("검색은 곡명, 가수, 앨범을 빈칸 없이 찾는다", async () => {
		render(<App />);
		await screen.findByText("가을 편지");
		fireEvent.change(screen.getByLabelText("곡명, 가수, 앨범 검색"), {
			target: { value: "을가" },
		});
		expect(screen.queryByText("가을 편지")).toBeNull();
		expect(screen.getByText("까치")).toBeTruthy();
	});
	it("용량이 경고선을 넘으면 알린다", async () => {
		status = {
			...READY,
			usage: { bytes: 19.2e9, files: 1, warn: 19e9, block: 19.9e9 },
		};
		render(<App />);
		expect(await screen.findByText(/mp3가 19.2GB예요/)).toBeTruthy();
	});
	it("지어낸 40곡을 찾아 ⌘A로 고르고 가수를 바꾸면 40곡을 보낸다", async () => {
		songs = Array.from({ length: 40 }, (_, i) =>
			song(100 + i, `노래 ${String(i).padStart(2, "0")}`, "갑가수"),
		);
		status = { ...READY, songs: 40 };
		render(<App />);
		await screen.findByText("노래 00");
		fireEvent.change(screen.getByLabelText("곡명, 가수, 앨범 검색"), {
			target: { value: "노래" },
		});
		fireEvent.keyDown(document.body, { key: "a", metaKey: true });
		expect(await screen.findByText("40곡 선택")).toBeTruthy();
		const side = screen.getByRole("complementary", { name: "고른 노래들" });
		fireEvent.click(within(side).getByText("수정"));
		const dialog = await screen.findByRole("dialog");
		fireEvent.change(within(dialog).getByLabelText("가수"), {
			target: { value: "갑, 을" },
		});
		// 가수가 여럿이면 미리 보기에서 눈에 띈다
		expect(
			within(dialog).getAllByTitle("가수가 여럿이에요(쉼표로 나뉨)"),
		).toHaveLength(40);
		fireEvent.click(within(dialog).getByText("40곡 저장"));
		await waitFor(() => {
			const body = calls.find((c) => c.path === "/api/edit")?.body as {
				ids: number[];
				artist: string;
			};
			expect(body.ids).toHaveLength(40);
			expect(body.artist).toBe("갑, 을");
		});
	});
	it("한 곡 수정 창에서 고른 mp3를 함께 보낸다", async () => {
		render(<App />);
		fireEvent.click(await screen.findByText("가을 편지"));
		const more = await screen.findByLabelText("더 보기");
		fireEvent.click(more); // 메뉴를 연다
		fireEvent.click(await screen.findByRole("menuitem", { name: "수정" }));
		const dialog = await screen.findByRole("dialog", { name: "노래 수정" });
		await waitFor(() =>
			expect(calls.find((c) => c.path === "/api/edit/drop")?.body).toEqual({
				edit: true,
			}),
		);
		fireEvent.click(within(dialog).getByText("파일 고르기"));
		expect(await within(dialog).findByText("새 녹음.mp3")).toBeTruthy();
		expect(within(dialog).getByText("192kbps예요")).toBeTruthy();
		expect(within(dialog).getByText("48kHz로 맞춰요")).toBeTruthy();
		fireEvent.click(within(dialog).getByText("저장"));
		await waitFor(() =>
			expect(calls.find((c) => c.path === "/api/edit")?.body).toEqual({
				ids: [1],
				mp3: true,
			}),
		);
	});
	it("정리가 알린 것을 보인다", async () => {
		status = {
			...READY,
			alerts: ["보관함에 없는 mp3가 1개 있어요. 백업에서 되살려야 해요"],
		};
		render(<App />);
		expect(await screen.findByText(/보관함에 없는 mp3가 1개/)).toBeTruthy();
	});
});

describe("노래 추가", () => {
	it("네 칸이 있고, 없는 파일을 알린다", async () => {
		plan = {
			version: 2,
			songs: [
				{
					key: "s1",
					title: "새벽",
					artist: "여우",
					album: "첫차",
					length: "3:41",
					source: "애플",
					mp3: "여우-새벽.mp3",
					lyrics: null,
					art: null,
					mp3Seconds: 221,
					quality: "평균 192kbps예요(VBR)",
					rate: "48kHz로 맞춰요",
					exists: false,
					problems: ["가사가 없어요"],
				},
			],
			files: [
				{ id: "f1", name: "노래.txt", kind: "list", unused: false },
				{ id: "f2", name: "여우-새벽.mp3", kind: "mp3", unused: false },
			],
			refused: [],
		};
		render(<App />);
		fireEvent.click((await screen.findAllByText("노래 추가"))[0]);
		for (const name of ["노래", "곡 정보", "앨범아트", "가사"])
			expect(screen.getByRole("region", { name })).toBeTruthy();
		expect(
			await screen.findByText("앨범아트, 가사 파일이 아직 없어요"),
		).toBeTruthy();
		expect(screen.getByText("1곡 추가").closest("button")?.disabled).toBe(true);
		expect(screen.getByText("평균 192kbps예요(VBR)")).toBeTruthy(); // 음질은 알리기만
		expect(screen.getByText("48kHz로 맞춰요")).toBeTruthy();
		fireEvent.click(screen.getByText("제외"));
		await waitFor(() =>
			expect(calls.find((c) => c.path === "/api/ingest/remove")?.body).toEqual({
				song: "s1",
			}),
		);
	});
	it("가사 칸에 놓은 txt는 가사로 알린다", async () => {
		render(<App />);
		fireEvent.click((await screen.findAllByText("노래 추가"))[0]);
		const slot = screen.getByRole("region", { name: "가사" });
		fireEvent.drop(slot, {
			dataTransfer: { files: [new File(["x"], "말랑.txt")] },
		});
		await waitFor(() =>
			expect(calls.find((c) => c.path === "/api/ingest/hint")?.body).toEqual({
				kind: "lyrics",
				names: ["말랑.txt"],
			}),
		);
	});
});

describe("노래 추가: 보관함과 맞추기", () => {
	const row = (over: Record<string, unknown>) => ({
		key: "s1",
		title: "새벽",
		artist: "여우",
		album: "첫차",
		length: "3:41",
		source: "애플" as const,
		mp3: "여우-새벽.mp3",
		lyrics: "가사.txt",
		art: null,
		mp3Seconds: 221,
		exists: false,
		problems: [],
		kind: "new" as const,
		renames: [],
		questions: [],
		libraryArt: false,
		notes: [],
		open: 0,
		...over,
	});
	it("정할 것을 다 고르기 전에는 시작할 수 없다", async () => {
		plan = {
			version: 3,
			songs: [
				row({
					key: "s1",
					kind: "decide",
					open: 1,
					questions: [
						{
							id: "artist:gana",
							kind: "artist",
							text: "GANA는 보관함의 가나와 같은 가수인가요?",
							options: [
								{ value: "가나", label: "같은 가수예요" },
								{ value: "", label: "다른 가수예요" },
							],
							answer: null,
							blocking: true,
						},
					],
				}),
				row({
					key: "s2",
					title: "아침",
					libraryArt: true,
					notes: ["보관함 그림을 써요"],
					renames: [
						{
							id: "artist:Nova Kim",
							field: "artist",
							before: "Nova Kim",
							after: "nova kim",
							kept: false,
						},
					],
				}),
				row({
					key: "file:f3",
					title: "가곡",
					artist: "갑",
					kind: "replace",
					lyrics: null,
				}),
			],
			files: [
				{ id: "f1", name: "노래.txt", kind: "list", unused: false },
				{ id: "f2", name: "여우-새벽.mp3", kind: "mp3", unused: false },
				{ id: "f3", name: "갑-가곡.mp3", kind: "mp3", unused: false },
			],
			refused: [],
			summary: "새 곡 2 · mp3 바꾸기 1",
			counts: { new: 1, replace: 1, same: 0, skip: 0, decide: 1 },
			open: 1,
			ready: false,
			checking: { done: 12, total: 60 },
		};
		render(<App />);
		fireEvent.click((await screen.findAllByText("노래 추가"))[0]);
		expect(await screen.findByText("새 곡 2 · mp3 바꾸기 1")).toBeTruthy();
		expect(screen.getByText("정할 것 1")).toBeTruthy();
		expect(screen.getByText("정할 것 1개를 골라 주세요")).toBeTruthy();
		expect(screen.getByText("가수 확인 중 12/60")).toBeTruthy();
		expect(screen.getByText("mp3만 바꾸기")).toBeTruthy();
		expect(screen.getByText("보관함 그림을 써요")).toBeTruthy();
		expect(screen.getByText("Nova Kim → nova kim")).toBeTruthy();
		const go = screen.getByText("1곡 추가 · mp3 1개 바꾸기").closest("button");
		expect(go?.disabled).toBe(true);
		// 곡 번호 같은 속 값은 보이지 않는다
		expect(screen.queryByText(/track_id|file:f3/)).toBeNull();
		fireEvent.click(screen.getByText("같은 가수예요"));
		await waitFor(() =>
			expect(calls.find((c) => c.path === "/api/ingest/answer")?.body).toEqual({
				id: "artist:gana",
				value: "가나",
			}),
		);
		fireEvent.click(screen.getByText("그대로 두기"));
		await waitFor(() =>
			expect(calls.find((c) => c.path === "/api/ingest/keep")?.body).toEqual({
				id: "artist:Nova Kim",
				keep: true,
			}),
		);
	});
	it("가수 확인이 끝나기 전에 시작하면 한 번 묻는다", async () => {
		plan = {
			version: 5,
			songs: [row({ key: "s1" })],
			files: [{ id: "f1", name: "노래.txt", kind: "list", unused: false }],
			refused: [],
			summary: "새 곡 1 · mp3 바꾸기 0",
			counts: { new: 1, replace: 0, same: 0, skip: 0, decide: 0 },
			open: 0,
			ready: true,
			checking: { done: 2, total: 5 },
		};
		render(<App />);
		fireEvent.click((await screen.findAllByText("노래 추가"))[0]);
		fireEvent.click(await screen.findByText("1곡 추가"));
		expect(
			await screen.findByText(
				"가수 확인이 아직 안 끝났어요. 그대로 시작할까요?",
			),
		).toBeTruthy();
		expect(calls.find((c) => c.path === "/api/batch")).toBeUndefined();
		fireEvent.click(screen.getByText("그대로 시작"));
		await waitFor(() =>
			expect(calls.find((c) => c.path === "/api/batch")).toBeTruthy(),
		);
	});
	it("확인하지 못한 가수는 따로 세고 다시 확인할 수 있다", async () => {
		plan = {
			version: 6,
			songs: [row({ key: "s1" })],
			files: [{ id: "f1", name: "노래.txt", kind: "list", unused: false }],
			refused: [],
			summary: "새 곡 1 · mp3 바꾸기 0",
			counts: { new: 1, replace: 0, same: 0, skip: 0, decide: 0 },
			open: 0,
			ready: true,
			checking: null,
			unchecked: 3,
		};
		render(<App />);
		fireEvent.click((await screen.findAllByText("노래 추가"))[0]);
		expect(await screen.findByText(/확인하지 못한 가수 3명/)).toBeTruthy();
		fireEvent.click(screen.getByText("다시 확인"));
		await waitFor(() =>
			expect(calls.find((c) => c.path === "/api/ingest/recheck")).toBeTruthy(),
		);
		// 확인이 끝났으면 묻지 않고 바로 시작한다
		fireEvent.click(screen.getByText("1곡 추가"));
		await waitFor(() =>
			expect(calls.find((c) => c.path === "/api/batch")).toBeTruthy(),
		);
	});
	it("서버가 된다고 하면 시작할 수 있다", async () => {
		plan = {
			version: 4,
			songs: [row({ key: "file:f3", kind: "replace", lyrics: null })],
			files: [{ id: "f3", name: "여우-새벽.mp3", kind: "mp3", unused: false }],
			refused: [],
			summary: "새 곡 0 · mp3 바꾸기 1",
			counts: { new: 0, replace: 1, same: 0, skip: 0, decide: 0 },
			open: 0,
			ready: true,
			checking: null,
		};
		render(<App />);
		fireEvent.click((await screen.findAllByText("노래 추가"))[0]);
		const go = (await screen.findByText("mp3 1개 바꾸기")).closest("button");
		expect(go?.disabled).toBe(false);
		expect(screen.getByText("모두 일치해요")).toBeTruthy();
	});
});

describe("이름", () => {
	const files = import.meta.glob(
		["./**/*.tsx", "./**/*.ts", "!./**/*.test.*"],
		{
			query: "?raw",
			import: "default",
			eager: true,
		},
	) as Record<string, string>;
	it("옛 이름이 남지 않는다", () => {
		const old = /꺼내기|노래 넣기|찾기|고치기|빼기/;
		for (const [name, text] of Object.entries(files))
			expect(old.test(text), name).toBe(false);
	});
});
