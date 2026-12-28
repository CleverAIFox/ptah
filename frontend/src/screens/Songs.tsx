import {
	ArrowDownAZIcon,
	ArrowUpAZIcon,
	BadgeCheckIcon,
	CircleAlertIcon,
	DownloadIcon,
	LayoutGridIcon,
	ListIcon,
	PencilIcon,
	PlusIcon,
	SearchIcon,
	XIcon,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import {
	api,
	type Detail,
	type ExportWhich,
	type Song,
	type Status,
} from "@/api";
import {
	AlertDialog,
	AlertDialogCancel,
	AlertDialogContent,
	AlertDialogDescription,
	AlertDialogFooter,
	AlertDialogHeader,
	AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
	Dialog,
	DialogContent,
	DialogDescription,
	DialogFooter,
	DialogHeader,
	DialogTitle,
} from "@/components/ui/dialog";
import {
	Empty,
	EmptyContent,
	EmptyDescription,
	EmptyHeader,
	EmptyMedia,
	EmptyTitle,
} from "@/components/ui/empty";
import {
	InputGroup,
	InputGroupAddon,
	InputGroupInput,
} from "@/components/ui/input-group";
import { Kbd } from "@/components/ui/kbd";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { bare, clock, hours } from "@/lyrics";
import { Bar, Cover, useFail } from "@/parts";
import { EditSong } from "./EditSong";

type Look = "list" | "grid";

/** 보관함. 가운데 목록이나 표지, 누르면 오른쪽에 앨범아트와 가사. */
export function Library({
	songs,
	status,
	q,
	setQ,
	onAdd,
	onChanged,
	onStarted,
	look: firstLook = "list",
}: {
	songs: Song[];
	status: Status | null;
	q: string;
	setQ: (q: string) => void;
	onAdd: () => void;
	/** 고친 뒤 목록을 다시 읽는다. said는 알릴 말 */
	onChanged: (said: string) => void;
	onStarted: (command: string | null) => void;
	look?: Look;
}) {
	const fail = useFail();
	const [pick, setPick] = useState<Song | null>(() =>
		window.innerWidth > 1080 ? (songs[0] ?? null) : null,
	);
	const [detail, setDetail] = useState<Detail | null>(null);
	const [editing, setEditing] = useState<Detail | null>(null);
	const [desc, setDesc] = useState(false);
	const [look, setLook] = useState<Look>(firstLook);
	const [chosen, setChosen] = useState<Set<number>>(new Set());
	const [exporting, setExporting] = useState(false);
	const box = useRef<HTMLInputElement>(null);

	useEffect(() => {
		const key = (e: KeyboardEvent) => {
			if ((e.metaKey || e.ctrlKey) && e.key === "f") {
				e.preventDefault();
				box.current?.focus();
			}
			if (e.key === "Escape" && !editing && !exporting) setPick(null);
		};
		window.addEventListener("keydown", key);
		return () => window.removeEventListener("keydown", key);
	}, [editing, exporting]);

	// 고른 노래의 가사를 받는다. 다른 노래를 고르면 늦게 온 답은 버린다
	useEffect(() => {
		setDetail(null);
		if (!pick) return;
		let live = true;
		api.song(pick.id).then((d) => live && setDetail(d), fail);
		return () => {
			live = false;
		};
	}, [pick, fail]);

	const rows = useMemo(() => {
		const w = bare(q);
		const hit = songs.filter(
			(s) =>
				!w || [s.title, s.artist, s.album].some((t) => bare(t).includes(w)),
		);
		return hit.sort(
			(a, b) => a.title.localeCompare(b.title, "ko") * (desc ? -1 : 1),
		);
	}, [songs, q, desc]);

	const albums = useMemo(
		() => new Set(songs.map((s) => s.album)).size,
		[songs],
	);
	const total = useMemo(
		() => songs.reduce((n, s) => n + s.seconds, 0),
		[songs],
	);
	const flip = (id: number, on: boolean) =>
		setChosen((now) => {
			const next = new Set(now);
			if (on) next.add(id);
			else next.delete(id);
			return next;
		});

	return (
		<>
			<Bar
				title="보관함"
				sub={`${songs.length}곡 · 앨범 ${status?.albums ?? albums}장 · ${hours(status?.seconds ?? total)}`}
			>
				<InputGroup className="w-56 max-w-full min-w-24">
					<InputGroupAddon>
						<SearchIcon />
					</InputGroupAddon>
					<InputGroupInput
						ref={box}
						type="search"
						aria-label="곡명, 가수, 앨범 찾기"
						placeholder="찾기"
						value={q}
						onChange={(e) => setQ(e.target.value)}
					/>
					<InputGroupAddon align="inline-end" className="max-lg:hidden">
						<Kbd className="in-data-[slot=input-group]:bg-muted">⌘F</Kbd>
					</InputGroupAddon>
				</InputGroup>
				<Button
					variant="ghost"
					size="icon"
					aria-label={desc ? "가나다순으로" : "가나다 거꾸로"}
					onClick={() => setDesc(!desc)}
				>
					{desc ? <ArrowUpAZIcon /> : <ArrowDownAZIcon />}
				</Button>
				<ToggleGroup
					value={[look]}
					onValueChange={(v) => v[0] && setLook(v[0] as Look)}
					aria-label="보기"
					className="max-sm:hidden"
				>
					<ToggleGroupItem value="list" aria-label="목록으로 보기">
						<ListIcon />
					</ToggleGroupItem>
					<ToggleGroupItem value="grid" aria-label="표지로 보기">
						<LayoutGridIcon />
					</ToggleGroupItem>
				</ToggleGroup>
				<Button
					variant="outline"
					aria-label="꺼내기"
					onClick={() => setExporting(true)}
				>
					<DownloadIcon data-icon="inline-start" />
					<span className="max-md:hidden">꺼내기</span>
				</Button>
				<Button onClick={onAdd}>
					<PlusIcon data-icon="inline-start" />
					<span className="max-sm:hidden">노래 넣기</span>
				</Button>
			</Bar>
			<div className="relative flex min-h-0 flex-1">
				<div className="min-w-0 flex-1 overflow-y-auto px-4 pb-6">
					{songs.length === 0 ? (
						<Empty className="h-full border-0">
							<EmptyHeader>
								<EmptyMedia variant="icon">
									<PlusIcon />
								</EmptyMedia>
								<EmptyTitle>아직 노래가 없어요</EmptyTitle>
								<EmptyDescription>
									목록, mp3, 가사, 앨범아트를 넣으면 여기에 모여요.
								</EmptyDescription>
							</EmptyHeader>
							<EmptyContent>
								<Button onClick={onAdd}>노래 넣기</Button>
							</EmptyContent>
						</Empty>
					) : rows.length === 0 ? (
						<Empty className="h-full border-0">
							<EmptyHeader>
								<EmptyMedia variant="icon">
									<SearchIcon />
								</EmptyMedia>
								<EmptyTitle>‘{q}’ 노래는 없어요</EmptyTitle>
								<EmptyDescription>
									다른 말로 찾아보거나 새로 넣어 보세요.
								</EmptyDescription>
							</EmptyHeader>
							<EmptyContent>
								<Button variant="outline" onClick={() => setQ("")}>
									찾기 지우기
								</Button>
							</EmptyContent>
						</Empty>
					) : look === "grid" ? (
						<Grid rows={rows} pick={pick} setPick={setPick} />
					) : (
						<List
							rows={rows}
							pick={pick}
							setPick={setPick}
							chosen={chosen}
							flip={flip}
						/>
					)}
				</div>
				{pick && (
					<Panel
						song={pick}
						detail={detail}
						onEdit={() => detail && setEditing(detail)}
						onClose={() => setPick(null)}
					/>
				)}
			</div>
			<EditSong
				song={editing}
				onClose={() => setEditing(null)}
				onSaved={(did) => {
					setEditing(null);
					onChanged(did || "고쳤어요");
					if (pick) api.song(pick.id).then(setDetail, fail);
				}}
			/>
			<Export
				open={exporting}
				onClose={() => setExporting(false)}
				chosen={songs.filter((s) => chosen.has(s.id))}
				found={q ? rows : null}
				all={songs}
				onStarted={(command) => {
					setExporting(false);
					onStarted(command);
				}}
			/>
		</>
	);
}

/** 표지로 보기. 화면 밖의 칸은 그리지 않고(`content-visibility`), 앨범아트는 보일 때 받는다. */
function Grid({
	rows,
	pick,
	setPick,
}: {
	rows: Song[];
	pick: Song | null;
	setPick: (s: Song) => void;
}) {
	return (
		<ul
			aria-label="노래 표지"
			className="grid grid-cols-[repeat(auto-fill,minmax(148px,1fr))] gap-x-4 gap-y-5 px-2 pt-1"
		>
			{rows.map((s) => (
				<li
					key={s.id}
					data-cell="cover"
					// content-visibility는 칸 밖의 그림을 자른다. 고른 표지의 테두리가 칸 안에 들도록 안쪽 여백을 둔다
					className="-m-1 p-1 [contain-intrinsic-size:auto_210px] [content-visibility:auto]"
				>
					<button
						type="button"
						onClick={() => setPick(s)}
						aria-pressed={pick?.id === s.id}
						className="group w-full rounded-xl text-left outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-4"
					>
						<Cover
							src={s.art}
							className={`aspect-square w-full rounded-xl shadow-sm transition-shadow group-hover:shadow-lg ${pick?.id === s.id ? "outline-2 outline-offset-2 outline-primary" : ""}`}
						/>
						<span className="mt-2.5 block truncate font-medium">{s.title}</span>
						<span className="block truncate text-[13px] text-muted-foreground">
							{s.artist}
						</span>
					</button>
				</li>
			))}
		</ul>
	);
}

/** 목록으로 보기. 앞의 칸으로 꺼낼 곡을 고른다. */
function List({
	rows,
	pick,
	setPick,
	chosen,
	flip,
}: {
	rows: Song[];
	pick: Song | null;
	setPick: (s: Song) => void;
	chosen: Set<number>;
	flip: (id: number, on: boolean) => void;
}) {
	return (
		<table className="w-full table-fixed border-separate border-spacing-0">
			<thead className="sticky top-0 z-10 bg-background text-left text-xs text-muted-foreground">
				<tr>
					<th className="h-8 w-9 border-b px-2 font-medium">
						<span className="sr-only">꺼낼 곡</span>
					</th>
					<th className="h-8 border-b px-2 font-medium">곡</th>
					<th className="h-8 border-b px-2 font-medium max-md:hidden">앨범</th>
					<th className="h-8 w-16 border-b px-2 text-right font-medium">
						길이
					</th>
				</tr>
			</thead>
			<tbody>
				{rows.map((s) => (
					<tr
						key={s.id}
						className={`group ${pick?.id === s.id ? "[&>*]:bg-primary/10" : "hover:[&>*]:bg-muted/70"}`}
					>
						<td className="rounded-l-xl px-2">
							<Checkbox
								aria-label={`${s.title} 꺼내기에 담기`}
								checked={chosen.has(s.id)}
								onCheckedChange={(on) => flip(s.id, on)}
							/>
						</td>
						<th scope="row" className="p-0 font-normal">
							<button
								type="button"
								onClick={() => setPick(s)}
								aria-pressed={pick?.id === s.id}
								className="flex w-full items-center gap-3 rounded-xl px-2 py-1.5 text-left outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset"
							>
								<Cover src={s.art} className="size-10 rounded-lg" />
								<span className="min-w-0">
									<span className="block truncate font-medium">{s.title}</span>
									<span className="block truncate text-[13px] text-muted-foreground">
										{s.artist}
									</span>
								</span>
							</button>
						</th>
						<td className="truncate px-2 text-[13px] text-muted-foreground max-md:hidden">
							{s.album}
						</td>
						<td className="rounded-r-xl px-3 text-right text-[13px] text-muted-foreground tabular-nums">
							{clock(s.seconds)}
						</td>
					</tr>
				))}
			</tbody>
		</table>
	);
}

/** 오른쪽 패널. 앨범아트, 곡 정보, 확인 도장, 가사(15px). */
function Panel({
	song,
	detail,
	onEdit,
	onClose,
}: {
	song: Song;
	detail: Detail | null;
	onEdit: () => void;
	onClose: () => void;
}) {
	return (
		<aside
			aria-label="고른 노래"
			className="relative w-80 shrink-0 overflow-y-auto border-l bg-background max-lg:absolute max-lg:inset-y-0 max-lg:right-0 max-lg:z-20 max-lg:shadow-2xl"
		>
			<div className="relative isolate px-5 pt-4 pb-4">
				{song.art && (
					// 시안처럼 패널 위쪽을 앨범아트 색으로 옅게 물들인다. 뜻은 없고 꾸밈이다
					<div
						aria-hidden="true"
						className="absolute inset-x-0 top-0 -z-10 h-96 overflow-hidden opacity-30 [mask-image:linear-gradient(black,transparent)]"
					>
						<img
							src={song.art}
							alt=""
							className="absolute -inset-10 size-[calc(100%+5rem)] object-cover blur-3xl"
						/>
					</div>
				)}
				<div className="mb-4 flex justify-end gap-1">
					<Button
						variant="ghost"
						size="icon-sm"
						aria-label="고치기"
						disabled={!detail}
						onClick={onEdit}
					>
						<PencilIcon />
					</Button>
					<Button
						variant="ghost"
						size="icon-sm"
						aria-label="닫기"
						onClick={onClose}
					>
						<XIcon />
					</Button>
				</div>
				<Cover
					src={song.art}
					className="mx-auto aspect-square w-56 rounded-2xl shadow-xl"
				/>
				<h2 className="mt-5 text-center text-lg leading-snug font-semibold text-balance">
					{song.title}
				</h2>
				<p className="mt-0.5 text-center">{song.artist}</p>
				<p className="mt-1 text-center text-[13px] text-balance text-muted-foreground">
					{song.album} · {clock(song.seconds)}
				</p>
				{detail && (
					<p className="mt-2 flex items-center justify-center gap-1.5 text-[13px] text-muted-foreground">
						{detail.verified ? (
							<>
								<BadgeCheckIcon aria-hidden="true" className="size-4" />
								확인했어요 · {detail.source}
							</>
						) : (
							<>
								<CircleAlertIcon
									aria-hidden="true"
									className="size-4 text-warn"
								/>
								아직 확인하지 않았어요 · {detail.source}
							</>
						)}
					</p>
				)}
			</div>
			<p className="px-6 pt-2 pb-8 text-[15px] leading-8 whitespace-pre-line">
				{detail ? detail.lyrics || "가사가 없어요" : "불러오고 있어요"}
			</p>
		</aside>
	);
}

/**
 * 꺼내기. 고른 곡, 찾은 곡, 모두 가운데 고른다. 다 된 곡(`done`)만 꺼낸다.
 * 서버가 폴더 고르기 창을 열고 이미 있는 파일을 알려 주면, 덮어쓸지 묻고 시작한다.
 */
function Export({
	open,
	onClose,
	chosen,
	found,
	all,
	onStarted,
}: {
	open: boolean;
	onClose: () => void;
	chosen: Song[];
	/** 찾는 중이 아니면 null */
	found: Song[] | null;
	all: Song[];
	onStarted: (command: string | null) => void;
}) {
	const fail = useFail();
	const [ask, setAsk] = useState<{
		which: ExportWhich;
		folder: string;
		existing: string[];
	} | null>(null);
	const [busy, setBusy] = useState(false);
	const ready = (list: Song[]) => list.filter((s) => s.done);
	const options: {
		label: string;
		songs: Song[];
		which: (ids: number[]) => ExportWhich;
	}[] = [
		{ label: "고른 곡", songs: ready(chosen), which: (ids) => ({ ids }) },
		...(found
			? [
					{
						label: "찾은 곡",
						songs: ready(found),
						which: (ids: number[]) => ({ ids }),
					},
				]
			: []),
		{ label: "다 된 곡 모두", songs: ready(all), which: () => ({ all: true }) },
	];
	const waiting = all.length - ready(all).length;

	const start = async (
		which: ExportWhich,
		folder: string,
		overwrite: boolean,
	) => {
		setBusy(true);
		try {
			const { command } = await api.exportStart(which, folder, overwrite);
			setAsk(null);
			onStarted(command);
		} catch (e) {
			fail(e);
		} finally {
			setBusy(false);
		}
	};
	const check = async (which: ExportWhich) => {
		setBusy(true);
		try {
			const seen = await api.exportCheck(which);
			setBusy(false);
			if (!seen.folder) return;
			if (seen.existing.length)
				setAsk({ which, folder: seen.folder, existing: seen.existing });
			else await start(which, seen.folder, false);
		} catch (e) {
			setBusy(false);
			fail(e);
		}
	};

	return (
		<>
			<Dialog open={open && !ask} onOpenChange={(o) => !o && onClose()}>
				<DialogContent>
					<DialogHeader>
						<DialogTitle>꺼내기</DialogTitle>
						<DialogDescription>
							다 된 mp3를 고른 폴더에 담아요.
							{waiting > 0 && ` 아직 만들고 있는 ${waiting}곡은 빠져요.`}
						</DialogDescription>
					</DialogHeader>
					<div className="flex flex-col gap-2">
						{options.map((o) => (
							<Button
								key={o.label}
								variant="outline"
								size="lg"
								className="justify-between"
								disabled={busy || o.songs.length === 0}
								onClick={() => check(o.which(o.songs.map((s) => s.id)))}
							>
								<span>{o.label}</span>
								<span className="tabular-nums">{o.songs.length}곡</span>
							</Button>
						))}
					</div>
					<DialogFooter>
						<Button variant="ghost" onClick={onClose}>
							취소
						</Button>
					</DialogFooter>
				</DialogContent>
			</Dialog>
			<AlertDialog open={ask !== null} onOpenChange={(o) => !o && setAsk(null)}>
				<AlertDialogContent>
					<AlertDialogHeader>
						<AlertDialogTitle>
							이미 있는 파일이 {ask?.existing.length ?? 0}개예요. 덮어쓸까요?
						</AlertDialogTitle>
						<AlertDialogDescription>{ask?.folder}</AlertDialogDescription>
					</AlertDialogHeader>
					<ul className="max-h-48 overflow-y-auto rounded-2xl bg-muted px-4 py-2 text-[13px]">
						{ask?.existing.map((name) => (
							<li key={name} className="truncate py-0.5">
								{name}
							</li>
						))}
					</ul>
					<AlertDialogFooter>
						<AlertDialogCancel>취소</AlertDialogCancel>
						<Button
							variant="outline"
							disabled={busy}
							onClick={() => ask && start(ask.which, ask.folder, false)}
						>
							있는 것은 두기
						</Button>
						<Button
							disabled={busy}
							onClick={() => ask && start(ask.which, ask.folder, true)}
						>
							덮어쓰기
						</Button>
					</AlertDialogFooter>
				</AlertDialogContent>
			</AlertDialog>
		</>
	);
}
