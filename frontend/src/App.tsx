// 앱의 뼈대: 왼쪽 메뉴, 화면 바꾸기, 일 진행, 알림, 되돌리기. 시안의 App과 Side와 같다.
import {
	CircleAlertIcon,
	CloudOffIcon,
	LibraryIcon,
	ListMusicIcon,
	PlayIcon,
	PlusIcon,
	SquareIcon,
	Undo2Icon,
	XIcon,
} from "lucide-react";
import {
	type CSSProperties,
	useCallback,
	useEffect,
	useMemo,
	useRef,
	useState,
} from "react";
import { Add } from "@/add";
import {
	api,
	type Change,
	type Job,
	type Playlist,
	Problem,
	type Song,
	type Status,
} from "@/api";
import { CloseAsk, Cover, gb, NewVersionNote } from "@/common";
import { Library, Naming } from "@/library";
import { byName } from "@/order";
import { Player, usePlayer } from "@/player";
import { Review } from "@/review";
import { Button } from "@/ui/button";
import {
	Empty,
	EmptyContent,
	EmptyDescription,
	EmptyHeader,
	EmptyMedia,
	EmptyTitle,
} from "@/ui/empty";
import { Progress } from "@/ui/progress";
import {
	Sidebar,
	SidebarContent,
	SidebarFooter,
	SidebarGroup,
	SidebarGroupContent,
	SidebarGroupLabel,
	SidebarHeader,
	SidebarInset,
	SidebarMenu,
	SidebarMenuBadge,
	SidebarMenuButton,
	SidebarMenuItem,
	SidebarProvider,
	useSidebar,
} from "@/ui/sidebar";
import { Spinner } from "@/ui/spinner";
import { TooltipProvider } from "@/ui/tooltip";

type View = "library" | "add" | "review";
// undo가 있으면 그 번호를 되돌리는 단추를 단다
type Toast = { text: string; undo?: number };

export function App() {
	const [view, setView] = useState<View>("library");
	const [q, setQ] = useState("");
	const [status, setStatus] = useState<Status>({
		state: "opening",
		text: "",
		done: 0,
	});
	const [songs, setSongs] = useState<Song[]>([]);
	const [lists, setLists] = useState<Playlist[]>([]);
	const [open, setOpen] = useState<number | null>(null);
	const [job, setJob] = useState<Job | null>(null);
	const [toast, setToast] = useState<Toast | null>(null);
	const p = usePlayer();
	const ready = status.state === "ready";
	const say = useCallback(
		(text: string, undo?: number) => setToast({ text, undo }),
		[],
	);

	const loadStatus = useCallback(async () => {
		try {
			setStatus(await api.status());
		} catch {
			setStatus((s) => ({
				...s,
				state: "offline",
				text: "Ptah 서버에 닿지 않아요",
			}));
		}
	}, []);
	const { refresh } = p;
	const load = useCallback(async () => {
		try {
			const [s, l] = await Promise.all([api.songs(), api.playlists()]);
			s.sort((a, b) => byName(a.title, b.title));
			setSongs(s);
			setLists(l);
			refresh(s);
		} catch (e) {
			if (e instanceof Problem && e.offline) void loadStatus();
		}
		void loadStatus();
	}, [loadStatus, refresh]);

	// 열기와 깨우기는 자주, 열린 뒤에는 가끔 본다
	useEffect(() => {
		void loadStatus();
		const t = setInterval(loadStatus, ready ? 15000 : 1000);
		return () => clearInterval(t);
	}, [ready, loadStatus]);
	useEffect(() => {
		if (ready) void load();
	}, [ready, load]);

	// 하던 일. 돌고 있으면 자주 읽고, 끝나면 알리고 다시 읽는다
	const watching = useRef(false);
	const watch = useCallback(async () => {
		if (watching.current) return;
		watching.current = true;
		try {
			for (;;) {
				const j = await api.job().catch(() => null);
				setJob(j);
				if (!j || j.code !== null) {
					if (j?.message) say(j.message);
					await load();
					return;
				}
				await new Promise((r) => setTimeout(r, 700));
			}
		} finally {
			watching.current = false;
		}
	}, [load, say]);
	useEffect(() => {
		api
			.job()
			.then((j) => {
				setJob(j);
				if (j && j.code === null) void watch();
			})
			.catch(() => undefined);
	}, [watch]);

	const begin = useCallback(
		async (work: Promise<{ command: string | null }>) => {
			try {
				const got = await work;
				if (got.command) void watch();
			} catch (e) {
				say(e instanceof Problem ? e.message : "다시 해 주세요");
			}
		},
		[watch, say],
	);

	const undo = useCallback(
		async (id: number) => {
			try {
				await api.undo(id);
				say("되돌렸어요");
			} catch (e) {
				say(e instanceof Problem ? e.message : "되돌리지 못했어요");
			}
			await load();
		},
		[load, say],
	);
	useEffect(() => {
		const f = (e: KeyboardEvent) => {
			if (
				(e.metaKey || e.ctrlKey) &&
				!e.shiftKey &&
				e.key === "z" &&
				!(e.target as HTMLElement).closest("input,textarea")
			) {
				e.preventDefault();
				if (status.undo) void undo(status.undo.id);
			}
		};
		addEventListener("keydown", f);
		return () => removeEventListener("keydown", f);
	}, [status.undo, undo]);
	useEffect(() => {
		if (!toast) return;
		const t = setTimeout(
			() => setToast(null),
			toast.undo !== undefined ? 8000 : 4000,
		);
		return () => clearTimeout(t);
	}, [toast]);

	const named = (l: Song[], verb: string) =>
		l.length > 1
			? `${l.length}곡을 ${verb}했어요`
			: `‘${l[0].title}’을 ${verb}했어요`;
	const remove = async (l: Song[]) => {
		try {
			const done = await api.remove(l.map((s) => s.id));
			p.forget(new Set(l.map((s) => s.id)));
			say(named(l, "삭제"), done.undo);
		} catch (e) {
			say(e instanceof Problem ? e.message : "삭제하지 못했어요");
		}
		await load();
	};
	const edit = (l: Song[], change: Change) =>
		void begin(
			api.edit(
				l.map((s) => s.id),
				change,
			),
		);
	const listCall = async (work: Promise<unknown>) => {
		try {
			await work;
		} catch (e) {
			say(e instanceof Problem ? e.message : "다시 해 주세요");
		}
		setLists(await api.playlists().catch(() => lists));
	};
	const tracksOf = (id: number) => lists.find((x) => x.id === id)?.tracks ?? [];
	const putIn = (id: number, ids: number[]) => {
		const was = tracksOf(id);
		void listCall(
			api.setPlaylist(id, [...was, ...ids.filter((i) => !was.includes(i))]),
		);
	};
	const takeOut = (id: number, ids: number[]) =>
		void listCall(
			api.setPlaylist(
				id,
				tracksOf(id).filter((i) => !ids.includes(i)),
			),
		);
	const reorder = (id: number, ids: number[]) => {
		setLists((l) => l.map((x) => (x.id === id ? { ...x, tracks: ids } : x)));
		void listCall(api.setPlaylist(id, ids));
	};

	const byId = useMemo(() => new Map(songs.map((s) => [s.id, s])), [songs]);
	const list = lists.find((l) => l.id === open);
	const shown = list
		? list.tracks.flatMap((i) => (byId.has(i) ? [byId.get(i) as Song] : []))
		: songs;
	const undoText = status.undo
		? `되돌리기: ${status.undo.songs}곡 ${status.undo.kind}`
		: "";

	return (
		<TooltipProvider>
			<SidebarProvider
				style={{ "--sidebar-width": "15rem" } as CSSProperties}
				className="h-svh min-h-0"
			>
				<Side
					{...{
						view,
						setView,
						q,
						setQ,
						lists,
						open,
						setOpen,
						putIn,
						status,
						songs,
						job,
					}}
					newList={async (name) => {
						try {
							const made = await api.newPlaylist(name);
							setLists(await api.playlists());
							setOpen(made.id);
							setView("library");
						} catch (e) {
							say(e instanceof Problem ? e.message : "만들지 못했어요");
						}
					}}
					pause={() => void api.pause().catch(() => undefined)}
					resume={() => void begin(api.resume())}
					closeJob={() => setJob(null)}
				/>
				<SidebarInset className="relative min-h-0 min-w-0 overflow-hidden">
					{toast && (
						<div
							role="status"
							className={`bg-foreground text-background absolute left-1/2 z-40 flex h-11 -translate-x-1/2 items-center gap-3 rounded-full pr-2 pl-5 text-sm whitespace-nowrap shadow-2xl ${p.now ? "bottom-[100px]" : "bottom-6"}`}
						>
							<span className={toast.undo !== undefined ? "" : "pr-3"}>
								{toast.text}
							</span>
							{toast.undo !== undefined && (
								<button
									type="button"
									onClick={() => {
										setToast(null);
										if (toast.undo !== undefined) void undo(toast.undo);
									}}
									className="hover:bg-background/15 focus-visible:ring-background flex h-8 items-center gap-1.5 rounded-full px-3 font-semibold outline-none focus-visible:ring-2"
								>
									<Undo2Icon className="size-4" />
									되돌리기
								</button>
							)}
						</div>
					)}
					{!ready ? (
						<Gate
							status={status}
							retry={() => void api.reopen().then(loadStatus, loadStatus)}
						/>
					) : view === "library" ? (
						<Library
							key={open ?? ""}
							{...{ q, setQ, lists, list, p, edit, putIn, takeOut, reorder }}
							remove={(l) => void remove(l)}
							songs={shown}
							all={songs}
							seconds={status.seconds ?? 0}
							add={() => setView("add")}
							rename={(id, name) => void listCall(api.renamePlaylist(id, name))}
							drop={(id) => {
								setOpen(null);
								void listCall(api.dropPlaylist(id));
							}}
							download={(ids) => void begin(api.download(ids))}
							undo={
								status.undo
									? {
											text: undoText,
											run: (
												(id) => () =>
													void undo(id)
											)(status.undo.id),
										}
									: undefined
							}
						/>
					) : view === "add" ? (
						<Add
							start={() => {
								setQ("");
								setView("library");
								void watch();
							}}
							back={() => setView("library")}
							say={say}
						/>
					) : (
						<Review
							back={() => setView("library")}
							changed={() => void watch()}
							say={say}
						/>
					)}
					<Player p={p} />
				</SidebarInset>
			</SidebarProvider>
			<CloseAsk />
		</TooltipProvider>
	);
}

/** 보관함이 아직 열리지 않았을 때. 빈 보관함처럼 보이지 않게 까닭을 보인다. */
function Gate({ status, retry }: { status: Status; retry: () => void }) {
	if (status.state === "opening" || status.state === "waking")
		return (
			<Empty className="h-full border-0">
				<EmptyHeader>
					<EmptyMedia variant="icon">
						<Spinner />
					</EmptyMedia>
					<EmptyTitle>
						{status.state === "waking"
							? "보관함을 깨우는 중이에요"
							: "보관함을 여는 중이에요"}
					</EmptyTitle>
					{status.state === "waking" && (
						<EmptyDescription>
							오래 쓰지 않으면 보관함이 잠들어요. 깨우는 데 몇 분 걸릴 수
							있어요.
						</EmptyDescription>
					)}
				</EmptyHeader>
				{status.state === "waking" && (
					<EmptyContent className="w-64">
						<Progress value={status.done * 100} aria-label="깨우기" />
					</EmptyContent>
				)}
			</Empty>
		);
	return (
		<Empty className="h-full border-0">
			<EmptyHeader>
				<EmptyMedia variant="icon">
					<CloudOffIcon />
				</EmptyMedia>
				<EmptyTitle>{status.text || "보관함에 연결되지 않았어요"}</EmptyTitle>
				<EmptyDescription>
					곡은 그대로 있어요. 연결되면 다시 보여요.
				</EmptyDescription>
			</EmptyHeader>
			<EmptyContent>
				<Button variant="outline" onClick={retry}>
					다시 연결
				</Button>
			</EmptyContent>
		</Empty>
	);
}

type SideProps = {
	view: View;
	setView: (v: View) => void;
	q: string;
	setQ: (q: string) => void;
	lists: Playlist[];
	open: number | null;
	setOpen: (id: number | null) => void;
	putIn: (id: number, ids: number[]) => void;
	newList: (name: string) => void;
	status: Status;
	songs: Song[];
	job: Job | null;
	pause: () => void;
	resume: () => void;
	closeJob: () => void;
};

function Side(props: SideProps) {
	const { view, setView, q, setQ, lists, open, setOpen, status, songs } = props;
	const [naming, setNaming] = useState(false);
	const [over, setOver] = useState<number | null>(null);
	const { setOpenMobile } = useSidebar();
	const go = (v: View, query = "", list: number | null = null) => {
		setOpen(list);
		setView(v);
		setQ(query);
		setOpenMobile(false);
	};
	const top = useMemo(() => {
		const m = new Map<string, Song[]>();
		for (const s of songs) m.set(s.artist, [...(m.get(s.artist) ?? []), s]);
		return [...m]
			.sort(
				(a, b) => b[1].length - a[1].length || a[0].localeCompare(b[0], "ko"),
			)
			.slice(0, 6);
	}, [songs]);
	const review = status.review ?? 0;
	const warns = [
		status.usage &&
			status.usage.bytes >= status.usage.warn &&
			`mp3가 ${gb(status.usage.bytes)}예요. ${gb(status.usage.block)}를 넘으면 추가하지 못해요`,
		status.db &&
			status.db.bytes >= status.db.warn &&
			`보관함 DB가 ${gb(status.db.bytes)}예요`,
		status.backup?.warn,
		...(status.alerts ?? []),
	].filter((w): w is string => typeof w === "string" && w !== "");
	return (
		<Sidebar>
			<SidebarHeader className="px-4 pt-4">
				<div className="flex items-center gap-2.5">
					<img src="/brand/ptah-512.png" alt="" className="size-8 rounded-lg" />
					<span className="text-base font-semibold">Ptah</span>
				</div>
			</SidebarHeader>
			<SidebarContent>
				<SidebarGroup>
					<SidebarGroupContent>
						<SidebarMenu>
							<SidebarMenuItem>
								<SidebarMenuButton
									isActive={
										view === "library" &&
										open === null &&
										!top.some(([n]) => n === q)
									}
									onClick={() => go("library")}
								>
									<LibraryIcon />
									<span>보관함</span>
								</SidebarMenuButton>
								{status.songs !== undefined && (
									<SidebarMenuBadge className="text-muted-foreground tabular-nums">
										{status.songs}
									</SidebarMenuBadge>
								)}
							</SidebarMenuItem>
							<SidebarMenuItem>
								<SidebarMenuButton
									isActive={view === "add"}
									onClick={() => go("add")}
								>
									<PlusIcon />
									<span>노래 추가</span>
								</SidebarMenuButton>
							</SidebarMenuItem>
							{review > 0 && (
								<SidebarMenuItem>
									<SidebarMenuButton
										isActive={view === "review"}
										onClick={() => go("review")}
									>
										<CircleAlertIcon />
										<span>확인 필요</span>
									</SidebarMenuButton>
									<SidebarMenuBadge className="text-warn font-semibold tabular-nums">
										{review}
									</SidebarMenuBadge>
								</SidebarMenuItem>
							)}
						</SidebarMenu>
					</SidebarGroupContent>
				</SidebarGroup>
				<SidebarGroup>
					<SidebarGroupLabel className="pr-1">
						플레이리스트
						<Button
							variant="ghost"
							size="icon-xs"
							className="ml-auto"
							aria-label="새 플레이리스트"
							title="새 플레이리스트"
							onClick={() => setNaming(true)}
						>
							<PlusIcon />
						</Button>
					</SidebarGroupLabel>
					<SidebarGroupContent>
						<SidebarMenu>
							{lists.map((l) => (
								<SidebarMenuItem
									key={l.id}
									onDragOver={(e) => {
										e.preventDefault();
										setOver(l.id);
									}}
									onDragLeave={() => setOver(null)}
									onDrop={(e) => {
										e.preventDefault();
										setOver(null);
										const ids = e.dataTransfer
											.getData("text/plain")
											.split(",")
											.filter(Boolean)
											.map(Number);
										if (ids.length) props.putIn(l.id, ids);
									}}
								>
									<SidebarMenuButton
										className={
											over === l.id ? "ring-primary bg-primary/10 ring-2" : ""
										}
										isActive={view === "library" && open === l.id}
										onClick={() => go("library", "", l.id)}
									>
										<ListMusicIcon />
										<span>{l.name}</span>
									</SidebarMenuButton>
									<SidebarMenuBadge className="text-muted-foreground tabular-nums">
										{l.tracks.length}
									</SidebarMenuBadge>
								</SidebarMenuItem>
							))}
						</SidebarMenu>
					</SidebarGroupContent>
				</SidebarGroup>
				<SidebarGroup>
					<SidebarGroupLabel>많이 담은 가수</SidebarGroupLabel>
					<SidebarGroupContent>
						<SidebarMenu>
							{top.map(([name, l]) => (
								<SidebarMenuItem key={name}>
									<SidebarMenuButton
										isActive={view === "library" && open === null && q === name}
										onClick={() => go("library", name)}
									>
										<Cover src={l[0].art} className="size-5 rounded-full" />
										<span>{name}</span>
									</SidebarMenuButton>
									<SidebarMenuBadge className="text-muted-foreground tabular-nums">
										{l.length}
									</SidebarMenuBadge>
								</SidebarMenuItem>
							))}
						</SidebarMenu>
					</SidebarGroupContent>
				</SidebarGroup>
			</SidebarContent>
			<SidebarFooter className="flex flex-col gap-2 p-3">
				{warns.map((w) => (
					<div
						key={w}
						role="alert"
						className="border-warn/30 bg-warn/5 flex gap-2 rounded-2xl border p-3 text-[13px]"
					>
						<CircleAlertIcon className="text-warn mt-0.5 size-4 shrink-0" />
						<span>{w}</span>
					</div>
				))}
				<JobCard {...props} />
				<NewVersionNote />
			</SidebarFooter>
			<Naming
				open={naming}
				title="새 플레이리스트"
				start=""
				taken={lists.map((l) => l.name)}
				close={() => setNaming(false)}
				save={props.newList}
			/>
		</Sidebar>
	);
}

/** 하던 일의 진행. 노래 추가는 일곱 단계를 한 막대로 보인다. */
function JobCard({
	job,
	status,
	pause,
	resume,
	closeJob,
}: Pick<SideProps, "job" | "status" | "pause" | "resume" | "closeJob">) {
	const left = status.pending ?? [];
	const running = job !== null && job.code === null;
	if (!running && left.length && job?.code !== 0)
		return (
			<div
				className="bg-background ring-border flex flex-col gap-2.5 rounded-2xl p-3 ring-1"
				role="status"
			>
				<div className="flex items-center gap-2">
					<span className="flex-1 font-medium">일시정지됨</span>
					<Button
						variant="ghost"
						size="icon-xs"
						aria-label="계속"
						onClick={resume}
					>
						<PlayIcon />
					</Button>
				</div>
				<span className="text-muted-foreground text-xs">
					{job?.message ||
						"끝나지 않은 노래 추가가 있어요. 계속하면 이어서 해요"}
				</span>
			</div>
		);
	if (!job) return null;
	const end = !running;
	const total = job.total || 1;
	const value =
		job.step > 0
			? ((job.step - 1 + (end ? 1 : job.done / total)) / 7) * 100
			: (job.done / total) * 100;
	const title = end
		? job.code === 0
			? `${job.command} 완료`
			: "확인 필요"
		: job.step === 3
			? "가사 교정 중"
			: `${job.command} 중`;
	return (
		<div
			className="bg-background ring-border flex flex-col gap-2.5 rounded-2xl p-3 ring-1"
			role="status"
		>
			<div className="flex items-center gap-2">
				<span className="flex-1 font-medium">{title}</span>
				{end ? (
					<Button
						variant="ghost"
						size="icon-xs"
						aria-label="닫기"
						onClick={closeJob}
					>
						<XIcon />
					</Button>
				) : (
					job.command === "노래 추가" && (
						<Button
							variant="ghost"
							size="icon-xs"
							aria-label="일시정지"
							onClick={pause}
						>
							<SquareIcon />
						</Button>
					)
				)}
			</div>
			<Progress
				value={job.code === 0 && end ? 100 : value}
				aria-label={job.command}
			/>
			<div className="text-muted-foreground flex justify-between gap-2 text-xs">
				<span className="truncate">
					{end ? job.message : job.current || job.stage}
				</span>
				{!end && job.total ? (
					<span className="tabular-nums">
						{job.done}/{job.total}
					</span>
				) : null}
			</div>
			{end && job.parts && job.parts.length > 1 && (
				<ul className="flex flex-col gap-0.5 text-xs">
					{job.parts.map((p) => (
						<li
							key={p.name}
							className={p.ok ? "text-muted-foreground" : "text-warn"}
						>
							{p.name}: {p.message}
						</li>
					))}
				</ul>
			)}
			{end && job.problems.length > 0 && (
				<ul className="text-warn list-disc pl-4 text-xs">
					{job.problems.slice(0, 5).map((x) => (
						<li key={x}>{x}</li>
					))}
				</ul>
			)}
		</div>
	);
}
