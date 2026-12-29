// 보관함과 플레이리스트 화면. 시안의 Library, Many, One과 같다.
import {
	ArrowRightIcon,
	CheckIcon,
	DownloadIcon,
	ImageIcon,
	LayoutGridIcon,
	ListIcon,
	ListMusicIcon,
	ListPlusIcon,
	ListVideoIcon,
	MinusIcon,
	MoreHorizontalIcon,
	MusicIcon,
	PauseIcon,
	PencilIcon,
	PlayIcon,
	PlusIcon,
	SearchIcon,
	ShuffleIcon,
	Trash2Icon,
	Undo2Icon,
	XIcon,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import {
	api,
	base64,
	type Change,
	type Detail,
	type NewMp3,
	type Playlist,
	type Song,
} from "@/api";
import { Bar, Cover } from "@/common";
import { bare, byName, clock, head, INDEX } from "@/order";
import type { PlayerState } from "@/player";
import { Button } from "@/ui/button";
import {
	Dialog,
	DialogContent,
	DialogDescription,
	DialogFooter,
	DialogHeader,
	DialogTitle,
} from "@/ui/dialog";
import {
	DropdownMenu,
	DropdownMenuContent,
	DropdownMenuGroup,
	DropdownMenuItem,
	DropdownMenuLabel,
	DropdownMenuSeparator,
	DropdownMenuTrigger,
} from "@/ui/dropdown-menu";
import {
	Empty,
	EmptyContent,
	EmptyDescription,
	EmptyHeader,
	EmptyMedia,
	EmptyTitle,
} from "@/ui/empty";
import { Field, FieldLabel } from "@/ui/field";
import { Input } from "@/ui/input";
import { InputGroup, InputGroupAddon, InputGroupInput } from "@/ui/input-group";
import { Kbd } from "@/ui/kbd";
import { Textarea } from "@/ui/textarea";
import { ToggleGroup, ToggleGroupItem } from "@/ui/toggle-group";

type Key = "title" | "artist" | "album" | "seconds" | "none";
const minutes = (l: Song[]) =>
	Math.round(l.reduce((n, s) => n + s.seconds, 0) / 60);
const hours = (sec: number) =>
	`${Math.floor(sec / 3600)}시간 ${Math.floor((sec % 3600) / 60)}분`;

/** 눌러 정렬하는 열 머리. 다시 누르면 거꾸로. */
function Th({
	k,
	name,
	className = "",
	sort,
	setSort,
}: {
	k: Key;
	name: string;
	className?: string;
	sort: [Key, boolean];
	setSort: (s: [Key, boolean]) => void;
}) {
	return (
		<th
			aria-sort={
				sort[0] === k ? (sort[1] ? "descending" : "ascending") : undefined
			}
			className={`h-8 border-b px-2 font-medium ${className}`}
		>
			<button
				type="button"
				className="hover:text-foreground inline-flex h-6 items-center gap-1"
				onClick={() => setSort([k, sort[0] === k && !sort[1]])}
			>
				{name}
				{sort[0] === k && <span aria-hidden>{sort[1] ? "↓" : "↑"}</span>}
			</button>
		</th>
	);
}

export type LibraryProps = {
	q: string;
	setQ: (q: string) => void;
	songs: Song[];
	all: Song[];
	list?: Playlist;
	lists: Playlist[];
	p: PlayerState;
	add: () => void;
	remove: (l: Song[]) => void;
	edit: (l: Song[], change: Change) => void;
	putIn: (list: number, ids: number[]) => void;
	takeOut: (list: number, ids: number[]) => void;
	reorder: (list: number, ids: number[]) => void;
	rename: (list: number, name: string) => void;
	drop: (list: number) => void;
	download: (ids: number[] | "all") => void;
	undo?: { text: string; run: () => void };
	seconds: number;
};

export function Library(props: LibraryProps) {
	const { q, setQ, songs, list, lists, p } = props;
	const [gone, setGone] = useState(false);
	const [pick, setPick] = useState<Song | null>(null);
	const [sort, setSort] = useState<[Key, boolean]>([
		list ? "none" : "title",
		false,
	]);
	const scroller = useRef<HTMLDivElement>(null);
	const [look, setLook] = useState("list");
	const [edit, setEdit] = useState(false);
	const [naming, setNaming] = useState(false);
	const [dropping, setDropping] = useState(false);
	const box = useRef<HTMLInputElement>(null);
	const [many, setMany] = useState<Song[]>([]);
	useEffect(() => {
		const f = (e: KeyboardEvent) => {
			if ((e.metaKey || e.ctrlKey) && e.key === "f") {
				e.preventDefault();
				box.current?.focus();
			}
			if (e.key === "Escape" && !edit) {
				setPick(null);
				setMany([]);
			}
		};
		addEventListener("keydown", f);
		return () => removeEventListener("keydown", f);
	}, [edit]);
	const rows = useMemo(() => {
		const w = bare(q);
		const r = songs.filter((s) =>
			[s.title, s.artist, s.album].some((t) => bare(t).includes(w)),
		);
		const [k, d] = sort;
		if (k === "none") return r;
		const c = [...r].sort((a, b) =>
			k === "seconds"
				? a.seconds - b.seconds
				: byName(a[k], b[k]) || byName(a.title, b.title),
		);
		return d ? c.reverse() : c;
	}, [q, sort, songs]);
	const groups = useMemo(() => {
		const k = sort[0];
		if (k === "none" || k === "seconds")
			return [["", rows]] as [string, Song[]][];
		const m = new Map<string, Song[]>();
		for (const s of rows) {
			const h = head(s[k]);
			m.set(h, [...(m.get(h) ?? []), s]);
		}
		return [...m];
	}, [rows, sort]);
	const chosen = many.length > 1 ? many : pick ? [pick] : [];
	const has = (s: Song) => chosen.some((x) => x.id === s.id);
	const flat = groups.flatMap(([, l]) => l);
	const choose = (
		s: Song,
		e: { metaKey: boolean; ctrlKey: boolean; shiftKey: boolean },
	) => {
		if (e.metaKey || e.ctrlKey) {
			const l = has(s) ? chosen.filter((x) => x.id !== s.id) : [...chosen, s];
			setMany(l);
			setPick(l.at(-1) ?? null);
		} else if (e.shiftKey && pick) {
			const [a, b] = [
				flat.findIndex((x) => x.id === pick.id),
				flat.findIndex((x) => x.id === s.id),
			].sort((x, y) => x - y);
			setMany(flat.slice(a, b + 1));
		} else {
			setMany([]);
			setPick(s);
		}
	};
	const clear = () => {
		setMany([]);
		setPick(null);
	};
	useEffect(() => {
		const f = (e: KeyboardEvent) => {
			if (
				(e.metaKey || e.ctrlKey) &&
				e.key === "a" &&
				!(e.target as HTMLElement).closest("input,textarea")
			) {
				e.preventDefault();
				setMany(flat);
				setPick(flat[0] ?? null);
			}
		};
		addEventListener("keydown", f);
		return () => removeEventListener("keydown", f);
	}, [flat]);
	// 곡이 바뀌거나 지워지면 고른 것도 따라간다
	useEffect(() => {
		const by = new Map(songs.map((s) => [s.id, s]));
		setMany((l) =>
			l.flatMap((s) => (by.has(s.id) ? [by.get(s.id) as Song] : [])),
		);
		setPick((s) => (s ? (by.get(s.id) ?? null) : s));
	}, [songs]);
	const jump = (h: string) =>
		scroller.current
			?.querySelector(`[data-head="${h}"]`)
			?.scrollIntoView({ block: "start" });
	const ids = (l: Song[]) => l.map((s) => s.id);
	const moving = (e: React.DragEvent) =>
		e.dataTransfer.getData("text/plain").split(",").filter(Boolean).map(Number);
	// 플레이리스트 안에서 끌어 차례를 바꾼다(곡 차례 보기일 때)
	const canOrder = Boolean(list) && sort[0] === "none" && !q;
	const place = (e: React.DragEvent, target: Song) => {
		if (!list || !canOrder) return;
		e.preventDefault();
		const moved = moving(e);
		const rest = list.tracks.filter((i) => !moved.includes(i));
		const at = rest.indexOf(target.id);
		props.reorder(list.id, [
			...rest.slice(0, at < 0 ? rest.length : at),
			...moved,
			...rest.slice(at < 0 ? rest.length : at),
		]);
	};
	const albums = new Set(props.all.map((s) => s.albumId)).size;
	return (
		<>
			<Bar
				title={list ? list.name : "보관함"}
				sub={
					list
						? `${songs.length}곡 · ${minutes(songs)}분`
						: `${songs.length}곡 · 앨범 ${albums}장 · ${hours(props.seconds)}`
				}
			>
				<InputGroup className="w-56 max-w-full min-w-24">
					<InputGroupAddon>
						<SearchIcon />
					</InputGroupAddon>
					<InputGroupInput
						ref={box}
						type="search"
						aria-label="곡명, 가수, 앨범 검색"
						placeholder="검색"
						value={q}
						onChange={(e) => setQ(e.target.value)}
					/>
					<InputGroupAddon align="inline-end" className="max-lg:hidden">
						<Kbd>⌘F</Kbd>
					</InputGroupAddon>
				</InputGroup>
				<Button
					variant="ghost"
					size="icon"
					aria-label="재생"
					title="재생"
					onClick={() => p.playAll(rows, false)}
				>
					<PlayIcon className="fill-current" />
				</Button>
				<Button
					variant="ghost"
					size="icon"
					aria-label="셔플 재생"
					title="셔플 재생"
					onClick={() => p.playAll(rows, true)}
				>
					<ShuffleIcon />
				</Button>
				<ToggleGroup
					value={[look]}
					onValueChange={(v: string[]) => v[0] && setLook(v[0])}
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
				{props.undo && (
					<Button
						variant="ghost"
						size="icon"
						aria-label={props.undo.text}
						title={props.undo.text}
						onClick={props.undo.run}
					>
						<Undo2Icon />
					</Button>
				)}
				<Button
					variant="ghost"
					size="icon"
					aria-label={q || list ? `${rows.length}곡 다운로드` : "전체 다운로드"}
					title={q || list ? `${rows.length}곡 다운로드` : "전체 다운로드"}
					onClick={() => props.download(q || list ? ids(rows) : "all")}
				>
					<DownloadIcon />
				</Button>
				{list && (
					<DropdownMenu>
						<DropdownMenuTrigger
							render={
								<Button
									variant="ghost"
									size="icon"
									aria-label="플레이리스트 더 보기"
								/>
							}
						>
							<MoreHorizontalIcon />
						</DropdownMenuTrigger>
						<DropdownMenuContent align="end" className="w-48">
							<DropdownMenuItem onClick={() => setNaming(true)}>
								<PencilIcon />
								이름 바꾸기
							</DropdownMenuItem>
							<DropdownMenuItem
								variant="destructive"
								onClick={() => setDropping(true)}
							>
								<Trash2Icon />
								플레이리스트 삭제
							</DropdownMenuItem>
						</DropdownMenuContent>
					</DropdownMenu>
				)}
				<Button onClick={props.add}>
					<PlusIcon data-icon="inline-start" />
					<span className="max-sm:hidden">노래 추가</span>
				</Button>
			</Bar>
			<div className="flex min-h-0 flex-1">
				<div
					ref={scroller}
					className="min-w-0 flex-1 overflow-y-auto px-4 pb-6"
				>
					{rows.length === 0 && list && !q ? (
						<Empty className="h-full border-0">
							<EmptyHeader>
								<EmptyMedia variant="icon">
									<ListMusicIcon />
								</EmptyMedia>
								<EmptyTitle>아직 비어 있어요</EmptyTitle>
								<EmptyDescription>
									보관함의 곡을 왼쪽 ‘{list.name}’에 끌어다 놓으세요.
								</EmptyDescription>
							</EmptyHeader>
						</Empty>
					) : rows.length === 0 && !q ? (
						<Empty className="h-full border-0">
							<EmptyHeader>
								<EmptyMedia variant="icon">
									<ListMusicIcon />
								</EmptyMedia>
								<EmptyTitle>보관함이 비어 있어요</EmptyTitle>
								<EmptyDescription>노래를 추가해 보세요.</EmptyDescription>
							</EmptyHeader>
							<EmptyContent>
								<Button onClick={props.add}>노래 추가</Button>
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
									다른 말로 검색하거나 새로 추가해 보세요.
								</EmptyDescription>
							</EmptyHeader>
							<EmptyContent>
								<Button variant="outline" onClick={() => setQ("")}>
									검색어 지우기
								</Button>
							</EmptyContent>
						</Empty>
					) : look === "grid" ? (
						<div className="grid grid-cols-[repeat(auto-fill,minmax(148px,1fr))] gap-x-4 gap-y-5 px-2 pt-1">
							{rows.map((s) => (
								<button
									key={s.id}
									type="button"
									onClick={(e) => choose(s, e)}
									onDoubleClick={() => p.play(s, rows)}
									aria-pressed={has(s)}
									className="group focus-visible:ring-ring rounded-xl text-left outline-none focus-visible:ring-2 focus-visible:ring-offset-4"
								>
									<Cover
										src={s.art}
										className={`aspect-square w-full rounded-xl shadow-sm transition-shadow group-hover:shadow-lg ${has(s) ? "outline-primary outline-2 outline-offset-2" : ""}`}
									/>
									<span className="mt-2.5 block truncate font-medium">
										{s.title}
									</span>
									<span className="text-muted-foreground block truncate text-[13px]">
										{s.artist}
									</span>
								</button>
							))}
						</div>
					) : (
						<table className="w-full table-fixed border-separate border-spacing-0">
							<thead className="bg-background text-muted-foreground sticky top-0 z-10 text-left text-xs">
								<tr>
									<Th k="title" name="곡" sort={sort} setSort={setSort} />
									<Th
										k="artist"
										name="가수"
										className="w-[24%]"
										sort={sort}
										setSort={setSort}
									/>
									<Th
										k="album"
										name="앨범"
										className="w-[27%] max-md:hidden"
										sort={sort}
										setSort={setSort}
									/>
									<Th
										k="seconds"
										name="길이"
										className="w-16"
										sort={sort}
										setSort={setSort}
									/>
								</tr>
							</thead>
							{groups.map(([h, part]) => (
								<tbody key={h} data-head={h} className="scroll-mt-8">
									{h && (
										<tr>
											<th
												scope="rowgroup"
												colSpan={4}
												className="bg-background text-muted-foreground sticky top-8 z-[5] px-2 pt-3 pb-1 text-left text-[13px] font-semibold"
											>
												{h}
											</th>
										</tr>
									)}
									{part.map((s) => (
										<tr
											key={s.id}
											draggable
											onDragStart={(e) =>
												e.dataTransfer.setData(
													"text/plain",
													ids(has(s) ? chosen : [s]).join(","),
												)
											}
											onDragOver={(e) => canOrder && e.preventDefault()}
											onDrop={(e) => place(e, s)}
											aria-selected={has(s)}
											onClick={(e) => choose(s, e)}
											onDoubleClick={() => p.play(s, rows)}
											className={`group cursor-pointer select-none ${has(s) ? "[&>*]:bg-primary/10" : "hover:[&>*]:bg-muted/70"}`}
										>
											<th
												scope="row"
												className="rounded-l-lg px-2 py-1 font-normal"
											>
												<div className="flex items-center gap-3">
													<button
														type="button"
														aria-label={
															p.now?.id === s.id && p.on
																? `${s.title} 일시정지`
																: `${s.title} 재생`
														}
														onClick={(e) => {
															e.stopPropagation();
															setPick(s);
															p.play(s, rows);
														}}
														className="focus-visible:ring-ring relative shrink-0 rounded-md outline-none focus-visible:ring-2"
													>
														<Cover src={s.art} className="size-9 rounded-md" />
														<span
															className={`absolute inset-0 grid place-items-center rounded-md bg-black/45 text-white ${p.now?.id === s.id ? "" : "opacity-0 group-hover:opacity-100"}`}
														>
															{p.now?.id === s.id && p.on ? (
																<PauseIcon className="size-4 fill-current" />
															) : (
																<PlayIcon className="size-4 fill-current" />
															)}
														</span>
													</button>
													<button
														type="button"
														className={`truncate text-left font-medium outline-none focus-visible:underline ${p.now?.id === s.id ? "text-primary" : ""}`}
													>
														{s.title}
													</button>
												</div>
											</th>
											<td className="truncate px-2 text-[13px]">{s.artist}</td>
											<td className="text-muted-foreground truncate px-2 text-[13px] max-md:hidden">
												{s.album}
											</td>
											<td className="text-muted-foreground rounded-r-lg px-2 text-[13px] tabular-nums">
												{clock(s.seconds)}
											</td>
										</tr>
									))}
								</tbody>
							))}
						</table>
					)}
				</div>
				{look === "list" && groups.length > 1 && (
					<nav
						aria-label="글자로 이동"
						className="flex w-6 shrink-0 flex-col items-center justify-center py-2"
					>
						{INDEX.filter((h) => groups.some(([g]) => g === h)).map((h) => (
							<button
								key={h}
								type="button"
								onClick={() => jump(h)}
								className="text-primary hover:bg-muted focus-visible:ring-ring grid h-[18px] w-5 place-items-center rounded text-[11px] font-semibold outline-none focus-visible:ring-2"
							>
								{h}
							</button>
						))}
					</nav>
				)}
				{many.length > 1 && (
					<aside
						aria-label="고른 노래들"
						className="bg-background w-80 shrink-0 overflow-y-auto border-l px-5 pt-4 pb-6 max-lg:absolute max-lg:inset-y-0 max-lg:right-0 max-lg:z-20 max-lg:shadow-2xl"
					>
						<div className="mb-3 flex justify-end">
							<Button
								variant="ghost"
								size="icon-sm"
								aria-label="선택 해제"
								title="선택 해제"
								onClick={clear}
							>
								<XIcon />
							</Button>
						</div>
						<div aria-hidden className="relative mx-auto h-44 w-56">
							{many
								.slice(0, 3)
								.reverse()
								.map((s, i, l) => {
									const d = l.length - 1 - i;
									return (
										<Cover
											key={s.id}
											src={s.art}
											className={`absolute top-4 left-1/2 size-36 rounded-2xl shadow-lg ${["-translate-x-1/2", "-translate-x-[72%] -rotate-6 scale-90", "-translate-x-[28%] rotate-6 scale-90"][d]}`}
										/>
									);
								})}
						</div>
						<h2 className="mt-3 text-center text-lg font-semibold">
							{many.length}곡 선택
						</h2>
						<p className="text-muted-foreground text-center text-[13px]">
							{minutes(many)}분
						</p>
						<div className="mt-5 grid grid-cols-2 gap-2">
							<Button onClick={() => setEdit(true)}>
								<PencilIcon data-icon="inline-start" />
								수정
							</Button>
							<Button variant="outline" onClick={() => p.playAll(many, false)}>
								<PlayIcon data-icon="inline-start" className="fill-current" />
								재생
							</Button>
							<DropdownMenu>
								<DropdownMenuTrigger render={<Button variant="outline" />}>
									<ListPlusIcon data-icon="inline-start" />
									추가
								</DropdownMenuTrigger>
								<DropdownMenuContent className="w-48">
									<DropdownMenuGroup>
										<DropdownMenuLabel>플레이리스트에 추가</DropdownMenuLabel>
										{lists.map((x) => (
											<DropdownMenuItem
												key={x.id}
												onClick={() => props.putIn(x.id, ids(many))}
											>
												<ListMusicIcon />
												{x.name}
											</DropdownMenuItem>
										))}
									</DropdownMenuGroup>
								</DropdownMenuContent>
							</DropdownMenu>
							<Button
								variant="outline"
								onClick={() => props.download(ids(many))}
							>
								<DownloadIcon data-icon="inline-start" />
								다운로드
							</Button>
							{list && (
								<Button
									variant="outline"
									className="col-span-2"
									onClick={() => {
										props.takeOut(list.id, ids(many));
										clear();
									}}
								>
									<MinusIcon data-icon="inline-start" />
									플레이리스트에서 제외
								</Button>
							)}
							<Button
								variant="ghost"
								className="text-destructive hover:text-destructive col-span-2"
								onClick={() => setGone(true)}
							>
								<Trash2Icon data-icon="inline-start" />
								삭제
							</Button>
						</div>
						<ul className="mt-5 border-t pt-3">
							{many.slice(0, 50).map((s) => (
								<li key={s.id} className="flex items-center gap-3 py-1.5">
									<Cover src={s.art} className="size-8 rounded-md" />
									<span className="min-w-0">
										<span className="block truncate font-medium">
											{s.title}
										</span>
										<span className="text-muted-foreground block truncate text-xs">
											{s.artist}
										</span>
									</span>
								</li>
							))}
						</ul>
					</aside>
				)}
				{many.length < 2 && pick && (
					<Panel
						pick={pick}
						rows={rows}
						{...props}
						close={() => setPick(null)}
						editIt={() => setEdit(true)}
						removeIt={() => setGone(true)}
					/>
				)}
			</div>
			<Dialog open={gone} onOpenChange={setGone}>
				<DialogContent className="sm:max-w-md">
					<DialogHeader>
						<DialogTitle>
							{chosen.length > 1
								? `${chosen.length}곡을 삭제할까요?`
								: `‘${pick?.title}’을 삭제할까요?`}
						</DialogTitle>
						<DialogDescription>
							mp3, 곡 정보, 가사가 보관함에서 사라져요. 7일 안에는 되돌릴 수
							있어요.
						</DialogDescription>
					</DialogHeader>
					<DialogFooter>
						<Button variant="outline" onClick={() => setGone(false)}>
							취소
						</Button>
						<Button
							variant="destructive"
							onClick={() => {
								props.remove(chosen);
								setGone(false);
								clear();
							}}
						>
							삭제
						</Button>
					</DialogFooter>
				</DialogContent>
			</Dialog>
			{edit && many.length < 2 && pick && (
				<EditOne
					song={pick}
					close={() => setEdit(false)}
					save={(c) => {
						props.edit([pick], c);
						setEdit(false);
					}}
				/>
			)}
			{edit && many.length > 1 && (
				<Many
					songs={many}
					close={() => setEdit(false)}
					save={(v) => {
						props.edit(many, v);
						setEdit(false);
					}}
				/>
			)}
			{list && (
				<Naming
					open={naming}
					title="이름 바꾸기"
					start={list.name}
					taken={lists.filter((x) => x.id !== list.id).map((x) => x.name)}
					close={() => setNaming(false)}
					save={(name) => props.rename(list.id, name)}
				/>
			)}
			{list && (
				<Dialog open={dropping} onOpenChange={setDropping}>
					<DialogContent className="sm:max-w-md">
						<DialogHeader>
							<DialogTitle>
								‘{list.name}’ 플레이리스트를 삭제할까요?
							</DialogTitle>
							<DialogDescription>
								담긴 곡은 보관함에 그대로 남아요.
							</DialogDescription>
						</DialogHeader>
						<DialogFooter>
							<Button variant="outline" onClick={() => setDropping(false)}>
								취소
							</Button>
							<Button
								variant="destructive"
								onClick={() => {
									props.drop(list.id);
									setDropping(false);
								}}
							>
								삭제
							</Button>
						</DialogFooter>
					</DialogContent>
				</Dialog>
			)}
		</>
	);
}

/** 고른 노래 한 곡의 옆 칸. 가사를 함께 보인다. */
function Panel({
	pick,
	rows,
	p,
	list,
	lists,
	putIn,
	takeOut,
	download,
	close,
	editIt,
	removeIt,
}: LibraryProps & {
	pick: Song;
	rows: Song[];
	close: () => void;
	editIt: () => void;
	removeIt: () => void;
}) {
	const [detail, setDetail] = useState<Detail | null>(null);
	useEffect(() => {
		let live = true;
		setDetail(null);
		api
			.song(pick.id)
			.then((d) => live && setDetail(d))
			.catch(() => undefined);
		return () => {
			live = false;
		};
	}, [pick]);
	const playing = p.now?.id === pick.id && p.on;
	return (
		<aside
			aria-label="고른 노래"
			className="bg-background relative w-80 shrink-0 overflow-y-auto border-l max-lg:absolute max-lg:inset-y-0 max-lg:right-0 max-lg:z-20 max-lg:shadow-2xl"
		>
			<div className="relative isolate px-5 pt-4 pb-4">
				<div
					aria-hidden
					className="absolute inset-x-0 top-0 -z-10 h-96 overflow-hidden opacity-30 [mask-image:linear-gradient(black,transparent)]"
				>
					<Cover
						src={pick.art}
						className="absolute -inset-10 size-[calc(100%+5rem)] blur-3xl"
					/>
				</div>
				<div className="mb-3 flex justify-end gap-1">
					<DropdownMenu>
						<DropdownMenuTrigger
							render={
								<Button variant="ghost" size="icon-sm" aria-label="더 보기" />
							}
						>
							<MoreHorizontalIcon />
						</DropdownMenuTrigger>
						<DropdownMenuContent align="end" className="w-52">
							<DropdownMenuItem onClick={() => p.next(pick)}>
								<ListVideoIcon />
								다음에 재생
							</DropdownMenuItem>
							{list && (
								<DropdownMenuItem
									onClick={() => {
										takeOut(list.id, [pick.id]);
										close();
									}}
								>
									<MinusIcon />
									플레이리스트에서 제외
								</DropdownMenuItem>
							)}
							<DropdownMenuSeparator />
							<DropdownMenuGroup>
								<DropdownMenuLabel>플레이리스트에 추가</DropdownMenuLabel>
								{lists.map((x) => {
									const inside = x.tracks.includes(pick.id);
									return (
										<DropdownMenuItem
											key={x.id}
											disabled={inside}
											onClick={() => putIn(x.id, [pick.id])}
										>
											{inside ? <CheckIcon /> : <ListPlusIcon />}
											{x.name}
										</DropdownMenuItem>
									);
								})}
							</DropdownMenuGroup>
							<DropdownMenuSeparator />
							<DropdownMenuItem onClick={editIt}>
								<PencilIcon />
								수정
							</DropdownMenuItem>
							<DropdownMenuItem variant="destructive" onClick={removeIt}>
								<Trash2Icon />
								삭제
							</DropdownMenuItem>
						</DropdownMenuContent>
					</DropdownMenu>
					<Button
						variant="ghost"
						size="icon-sm"
						aria-label="닫기"
						onClick={close}
					>
						<XIcon />
					</Button>
				</div>
				<Cover
					src={pick.art}
					className="mx-auto aspect-square w-56 rounded-2xl shadow-xl"
				/>
				<h2 className="mt-5 text-center text-lg leading-snug font-semibold text-balance">
					{pick.title}
				</h2>
				<p className="mt-0.5 text-center">{pick.artist}</p>
				<p className="text-muted-foreground mt-1 text-center text-[13px] text-balance">
					{pick.album} · {clock(pick.seconds)}
				</p>
				<div className="mt-4 flex justify-center gap-2">
					<Button onClick={() => p.play(pick, rows)}>
						{playing ? (
							<PauseIcon data-icon="inline-start" className="fill-current" />
						) : (
							<PlayIcon data-icon="inline-start" className="fill-current" />
						)}
						{playing ? "일시정지" : "재생"}
					</Button>
					<Button variant="outline" onClick={() => download([pick.id])}>
						<DownloadIcon data-icon="inline-start" />
						다운로드
					</Button>
				</div>
			</div>
			<p className="px-6 pt-2 pb-8 text-[15px] leading-8 whitespace-pre-line">
				{detail ? detail.lyrics || "연주곡이에요" : ""}
			</p>
		</aside>
	);
}

/** 앨범아트 고르기. 고른 그림을 base64로 들고 있다. */
function useArt() {
	const [art, setArt] = useState<{
		name: string;
		data: string;
		url: string;
	} | null>(null);
	useEffect(
		() => () => {
			if (art) URL.revokeObjectURL(art.url);
		},
		[art],
	);
	const choose = async (file?: File) => {
		if (!file) return;
		setArt({
			name: file.name,
			data: await base64(file),
			url: URL.createObjectURL(file),
		});
	};
	return { art, choose };
}

/** 가수가 여럿("가, 나")이면 눈에 띄게. 쉼표 하나로 한 사람이 둘로 갈린다. */
export function Artist({ name }: { name: string }) {
	if (!name.includes(",")) return <span className="truncate">{name}</span>;
	return (
		<mark
			title="가수가 여럿이에요(쉼표로 나뉨)"
			className="truncate rounded bg-amber-200/70 px-1 text-inherit dark:bg-amber-400/30"
		>
			{name}
		</mark>
	);
}

/** 수정 창의 mp3 칸: 고르기 단추와 끌어다 놓기. 놓은 파일은 서버가 받는다. */
function useNewMp3() {
	const [mp3, setMp3] = useState<NewMp3 | null>(null);
	useEffect(() => {
		void api.dropToEdit(true).catch(() => undefined);
		const look = () =>
			setTimeout(() => {
				api
					.chosenMp3()
					.then(setMp3)
					.catch(() => undefined);
			}, 300);
		addEventListener("drop", look);
		return () => {
			removeEventListener("drop", look);
			void api.dropToEdit(false).catch(() => undefined);
		};
	}, []);
	const pick = async () => setMp3(await api.pickMp3());
	const clear = async () => {
		await api.clearMp3();
		setMp3(null);
	};
	return { mp3, pick, clear };
}

/** 한 곡 수정. 바꾼 칸만 보낸다. */
function EditOne({
	song,
	close,
	save,
}: {
	song: Song;
	close: () => void;
	save: (c: Change) => void;
}) {
	const [d, setD] = useState<Detail | null>(null);
	const [v, setV] = useState({
		title: "",
		artist: "",
		album: "",
		length: "",
		lyrics: "",
	});
	const { art, choose } = useArt();
	const { mp3, pick, clear } = useNewMp3();
	useEffect(() => {
		api
			.song(song.id)
			.then((x) => {
				setD(x);
				setV({
					title: x.title,
					artist: x.artist,
					album: x.album,
					length: clock(x.seconds),
					lyrics: x.lyrics,
				});
			})
			.catch(() => undefined);
	}, [song]);
	const change = (): Change => {
		if (!d) return {};
		const c: Change = {};
		for (const k of ["title", "artist", "album"] as const)
			if (v[k].trim() && v[k].trim() !== d[k]) c[k] = v[k].trim();
		if (v.length.trim() && v.length.trim() !== clock(d.seconds))
			c.length = v.length.trim();
		if (v.lyrics !== d.lyrics) c.lyrics = v.lyrics;
		if (art) c.art = art.data;
		if (mp3) c.mp3 = true;
		return c;
	};
	const set = (k: keyof typeof v) => (e: { target: { value: string } }) =>
		setV({ ...v, [k]: e.target.value });
	return (
		<Dialog open onOpenChange={(o) => !o && close()}>
			<DialogContent className="sm:max-w-2xl">
				<DialogHeader>
					<DialogTitle>노래 수정</DialogTitle>
					<DialogDescription className="sr-only">
						곡 정보와 가사를 수정합니다
					</DialogDescription>
				</DialogHeader>
				<div className="grid gap-6 sm:grid-cols-[180px_1fr]">
					<div className="flex flex-col gap-3">
						<label className="bg-muted/60 hover:bg-muted text-muted-foreground focus-within:ring-ring relative flex aspect-square cursor-pointer flex-col items-center justify-center gap-2 overflow-hidden rounded-2xl border border-dashed text-[13px] focus-within:ring-2">
							<Cover
								src={art?.url ?? song.art}
								className="absolute inset-0 size-full"
							/>
							<input
								type="file"
								accept="image/jpeg,image/png"
								className="sr-only"
								aria-label="앨범아트 선택"
								onChange={(e) => choose(e.target.files?.[0])}
							/>
						</label>
						<span className="text-muted-foreground text-center text-xs">
							{art ? art.name : "그림을 눌러 앨범아트 바꾸기"}
						</span>
						<section
							aria-label="mp3 파일"
							className="flex flex-col gap-1.5 rounded-2xl border border-dashed p-3 text-[13px]"
						>
							<span className="font-medium">mp3 파일</span>
							{mp3 ? (
								<span className="flex items-center gap-1.5">
									<MusicIcon className="size-3.5 shrink-0" />
									<span className="min-w-0 flex-1 truncate">
										{mp3.name}
										{mp3.quality && (
											<span className="text-muted-foreground block text-xs">
												{mp3.quality}
											</span>
										)}
										{mp3.rate && (
											<span className="text-muted-foreground block text-xs">
												{mp3.rate}
											</span>
										)}
									</span>
									{mp3.seconds !== null && (
										<span className="text-muted-foreground tabular-nums">
											{clock(mp3.seconds)}
										</span>
									)}
									<button
										type="button"
										aria-label="고른 mp3 취소"
										onClick={() => void clear()}
										className="hover:bg-muted rounded-full p-0.5"
									>
										<XIcon className="size-3.5" />
									</button>
								</span>
							) : (
								<span className="text-muted-foreground text-xs">
									새 mp3를 여기 끌어다 놓거나
								</span>
							)}
							<Button size="sm" variant="outline" onClick={() => void pick()}>
								파일 고르기
							</Button>
						</section>
					</div>
					<div className="grid grid-cols-[1fr_1fr] gap-x-3 gap-y-4">
						<Field>
							<FieldLabel htmlFor="t">곡명</FieldLabel>
							<Input id="t" value={v.title} onChange={set("title")} />
						</Field>
						<Field>
							<FieldLabel htmlFor="a">가수</FieldLabel>
							<Input id="a" value={v.artist} onChange={set("artist")} />
						</Field>
						<div className="col-span-2 grid grid-cols-[1fr_88px] gap-3">
							<Field>
								<FieldLabel htmlFor="b">앨범</FieldLabel>
								<Input id="b" value={v.album} onChange={set("album")} />
							</Field>
							<Field>
								<FieldLabel htmlFor="l">길이</FieldLabel>
								<Input
									id="l"
									value={v.length}
									onChange={set("length")}
									className="tabular-nums"
								/>
							</Field>
						</div>
						<Field className="col-span-2">
							<FieldLabel htmlFor="y">가사</FieldLabel>
							<Textarea
								id="y"
								value={v.lyrics}
								onChange={set("lyrics")}
								className="h-52 leading-6"
							/>
						</Field>
					</div>
				</div>
				<DialogFooter>
					<Button variant="outline" onClick={close}>
						취소
					</Button>
					<Button
						disabled={!d}
						onClick={() => {
							const c = change();
							if (Object.keys(c).length) save(c);
							else close();
						}}
					>
						저장
					</Button>
				</DialogFooter>
			</DialogContent>
		</Dialog>
	);
}

/** 여러 곡 수정: 비워 둔 칸은 그대로 두고, 저장하기 전에 무엇이 바뀌는지 보여 준다. */
function Many({
	songs,
	close,
	save,
}: {
	songs: Song[];
	close: () => void;
	save: (v: Change) => void;
}) {
	const [v, setV] = useState({ artist: "", album: "" });
	const { art, choose } = useArt();
	const FIELDS = [
		["artist", "가수"],
		["album", "앨범"],
	] as const;
	const now = (k: "artist" | "album") => {
		const u = [...new Set(songs.map((s) => s[k]))];
		return u.length > 1 ? `여러 값 (${u.length}개)` : u[0];
	};
	const diff = songs.flatMap((s) =>
		FIELDS.filter(([k]) => v[k].trim() && v[k].trim() !== s[k]).map(([k]) => ({
			s,
			k,
			from: s[k],
			to: v[k].trim(),
		})),
	);
	const hit = art ? songs.length : new Set(diff.map((d) => d.s)).size;
	return (
		<Dialog open onOpenChange={(o) => !o && close()}>
			<DialogContent className="sm:max-w-xl">
				<DialogHeader>
					<DialogTitle>{songs.length}곡 수정</DialogTitle>
					<DialogDescription>비워 둔 칸은 바뀌지 않아요.</DialogDescription>
				</DialogHeader>
				<div className="grid gap-4 sm:grid-cols-2">
					{FIELDS.map(([k, name]) => (
						<Field key={k}>
							<FieldLabel htmlFor={`m-${k}`}>{name}</FieldLabel>
							<Input
								id={`m-${k}`}
								placeholder={now(k)}
								value={v[k]}
								onChange={(e) => setV({ ...v, [k]: e.target.value })}
							/>
						</Field>
					))}
					<label className="hover:bg-muted focus-within:ring-ring flex h-9 cursor-pointer items-center justify-center gap-1.5 rounded-full border text-sm font-medium focus-within:ring-2 sm:col-span-2">
						<ImageIcon className="size-4" />
						{art?.name || "앨범아트 선택"}
						<input
							type="file"
							accept="image/jpeg,image/png"
							className="sr-only"
							onChange={(e) => choose(e.target.files?.[0])}
						/>
					</label>
				</div>
				{(diff.length > 0 || art) && (
					<section aria-label="바뀌는 내용">
						<h3 className="mb-1.5 text-[13px] font-semibold">바뀌는 내용</h3>
						<ul className="max-h-52 overflow-y-auto rounded-xl border px-3 py-1 text-[13px]">
							{art && (
								<li className="flex items-center gap-3 py-1.5">
									<Cover src={art.url} className="size-6 rounded" />
									<span>{songs.length}곡의 앨범아트</span>
								</li>
							)}
							{diff.map((d) => (
								<li
									key={`${d.s.id}-${d.from}-${d.to}`}
									className="grid grid-cols-[1fr_1.6fr] gap-3 py-1.5"
								>
									<span className="truncate font-medium">{d.s.title}</span>
									<span className="flex min-w-0 items-center gap-1.5">
										<span className="text-muted-foreground truncate line-through">
											{d.from}
										</span>
										<ArrowRightIcon className="text-muted-foreground size-3.5 shrink-0" />
										{d.k === "artist" ? (
											<Artist name={d.to} />
										) : (
											<span className="truncate">{d.to}</span>
										)}
									</span>
								</li>
							))}
						</ul>
					</section>
				)}
				<DialogFooter>
					<Button variant="outline" onClick={close}>
						취소
					</Button>
					<Button
						disabled={!hit}
						onClick={() =>
							save({
								...(v.artist.trim() && { artist: v.artist.trim() }),
								...(v.album.trim() && { album: v.album.trim() }),
								...(art && { art: art.data }),
							})
						}
					>
						{hit ? `${hit}곡 저장` : "저장"}
					</Button>
				</DialogFooter>
			</DialogContent>
		</Dialog>
	);
}

/** 플레이리스트 이름 짓기. */
export function Naming({
	open,
	title,
	start,
	taken,
	close,
	save,
}: {
	open: boolean;
	title: string;
	start: string;
	taken: string[];
	close: () => void;
	save: (name: string) => void;
}) {
	const [v, setV] = useState(start);
	useEffect(() => setV(start), [start]);
	const name = v.trim();
	const clash = taken.includes(name);
	return (
		<Dialog open={open} onOpenChange={(o) => !o && close()}>
			<DialogContent className="sm:max-w-sm">
				<DialogHeader>
					<DialogTitle>{title}</DialogTitle>
					<DialogDescription className={clash ? "text-warn" : "sr-only"}>
						{clash ? "같은 이름의 플레이리스트가 있어요" : "플레이리스트 이름"}
					</DialogDescription>
				</DialogHeader>
				<Input
					autoFocus
					aria-label="플레이리스트 이름"
					value={v}
					onChange={(e) => setV(e.target.value)}
					onKeyDown={(e) => {
						if (
							e.key === "Enter" &&
							!e.nativeEvent.isComposing &&
							name &&
							!clash
						) {
							save(name);
							close();
						}
					}}
				/>
				<DialogFooter>
					<Button variant="outline" onClick={close}>
						취소
					</Button>
					<Button
						disabled={!name || clash}
						onClick={() => {
							save(name);
							close();
						}}
					>
						적용
					</Button>
				</DialogFooter>
			</DialogContent>
		</Dialog>
	);
}
