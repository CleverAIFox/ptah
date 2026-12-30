// 노래 추가. 시안의 Add와 같다. 파일 내용은 서버(바구니)에만 있고 화면은 계획만 본다.
import {
	CheckIcon,
	CircleAlertIcon,
	FileAudioIcon,
	ImageIcon,
	ListMusicIcon,
	TextIcon,
	XIcon,
} from "lucide-react";
import { type ComponentType, useCallback, useEffect, useState } from "react";
import {
	api,
	type FileKind,
	type OneSong,
	type Plan,
	type Planned,
	Problem,
} from "@/api";
import { Bar } from "@/common";
import { Button } from "@/ui/button";
import {
	Dialog,
	DialogContent,
	DialogDescription,
	DialogFooter,
	DialogHeader,
	DialogTitle,
} from "@/ui/dialog";
import { Field, FieldLabel } from "@/ui/field";
import { Input } from "@/ui/input";
import { NativeSelect, NativeSelectOption } from "@/ui/native-select";
import {
	Table,
	TableBody,
	TableCell,
	TableHead,
	TableHeader,
	TableRow,
} from "@/ui/table";
import { Tabs, TabsList, TabsTrigger } from "@/ui/tabs";
import { Textarea } from "@/ui/textarea";

const SLOTS: {
	kind: FileKind;
	name: string;
	hint: string;
	unit: (n: number) => string;
	paste?: "list" | "lyrics";
	icon: ComponentType<{ className?: string }>;
}[] = [
	{
		kind: "mp3",
		name: "노래",
		hint: "mp3",
		unit: (n) => `mp3 ${n}개`,
		icon: FileAudioIcon,
	},
	{
		kind: "list",
		name: "곡 정보",
		hint: "txt 또는 붙여넣기",
		unit: (n) => `${n}곡`,
		paste: "list",
		icon: ListMusicIcon,
	},
	{
		kind: "art",
		name: "앨범아트",
		hint: "jpg, png",
		unit: (n) => `이미지 ${n}개`,
		icon: ImageIcon,
	},
	{
		kind: "lyrics",
		name: "가사",
		hint: "txt 또는 붙여넣기",
		unit: (n) => `가사 ${n}개`,
		paste: "lyrics",
		icon: TextIcon,
	},
];
const Ok = () => (
	<CheckIcon aria-label="있음" className="text-muted-foreground size-4" />
);
const Wait = () => (
	<span role="img" aria-label="아직 없음" className="text-muted-foreground/50">
		–
	</span>
);
const EMPTY: Plan = { version: 0, songs: [], files: [], refused: [] };

export function Add({
	start,
	back,
	say,
}: {
	start: () => void;
	back: () => void;
	say: (text: string) => void;
}) {
	const [how, setHow] = useState("many");
	const [plan, setPlan] = useState<Plan>(EMPTY);
	const [over, setOver] = useState<FileKind | null>(null);
	const [paste, setPaste] = useState<"list" | "lyrics" | null>(null);
	const [only, setOnly] = useState("all");
	// 가수 확인이 끝나기 전에 시작을 누르면 한 번 묻는다
	const [early, setEarly] = useState(false);
	const go = async () => {
		try {
			await api.add();
			start();
		} catch (e) {
			say(e instanceof Problem ? e.message : "추가하지 못했어요");
		}
	};
	const run = useCallback(
		async (work: Promise<Plan>) => {
			try {
				setPlan(await work);
			} catch (e) {
				say(e instanceof Problem ? e.message : "다시 해 주세요");
			}
		},
		[say],
	);
	// 창에 놓은 파일은 앱이 바구니에 바로 넣는다(app.py). 화면은 계획을 자주 다시 읽는다
	useEffect(() => {
		void run(api.plan());
		const t = setInterval(() => {
			api
				.plan()
				.then((p) => setPlan((was) => (was.version === p.version ? was : p)))
				.catch(() => undefined);
		}, 800);
		return () => clearInterval(t);
	}, [run]);
	const of = (k: FileKind) => plan.files.filter((f) => f.kind === k);
	const has = (k: FileKind) => of(k).length > 0;
	const wrong = plan.songs.filter((s) => s.problems.length);
	const deciding = plan.songs.filter((s) => (s.open ?? 0) > 0);
	const open = plan.open ?? 0;
	// 보관함이 열려 있으면 서버가 갈래를 나눈다: 보관함에 있는 곡은 mp3만 있어도 되고,
	// 보관함의 그림을 쓰는 앨범은 그림 파일이 없어도 된다(ADR-0015)
	const sorted = plan.ready !== undefined;
	// 한 곡으로 넣은 곡은 곡 정보 파일이 없어도 된다
	const missing = sorted
		? []
		: SLOTS.filter((s) =>
				s.kind === "list" ? !plan.songs.length : !has(s.kind),
			);
	const rows =
		only === "bad" ? wrong : only === "decide" ? deciding : plan.songs;
	const unused = plan.files.filter((f) => f.unused && f.kind !== "list");
	const ready = sorted
		? Boolean(plan.ready)
		: missing.length === 0 &&
			wrong.length === 0 &&
			plan.songs.length > 0 &&
			!unused.length;
	const counts = plan.counts;
	const label = !counts
		? plan.songs.length
			? `${plan.songs.length}곡 추가`
			: "추가"
		: [
				counts.new ? `${counts.new}곡 추가` : "",
				counts.replace ? `mp3 ${counts.replace}개 바꾸기` : "",
			]
				.filter(Boolean)
				.join(" · ") || "추가";
	const message = !plan.files.length
		? ""
		: missing.length
			? `${missing.map((s) => s.name).join(", ")} 파일이 아직 없어요`
			: wrong.length
				? `${wrong.length}곡을 확인해 주세요. 아직 추가하지 않았어요`
				: unused.length
					? `${unused.length}개 파일이 어느 곡의 것인지 골라 주세요`
					: open
						? `정할 것 ${open}개를 골라 주세요`
						: ready
							? "모두 일치해요"
							: "추가할 곡이 없어요";
	const count = (k: FileKind) =>
		k === "list" ? plan.songs.length : of(k).length;
	const names = (k: FileKind) => {
		const l = of(k);
		return l.length > 1
			? `${l[0].name} 외 ${l.length - 1}개`
			: (l[0]?.name ?? "");
	};
	const kindWord = {
		mp3: "노래",
		art: "앨범아트",
		lyrics: "가사",
		list: "곡 정보",
	};
	return (
		<>
			<Bar title="노래 추가">
				<Tabs value={how} onValueChange={setHow}>
					<TabsList>
						<TabsTrigger value="many">여러 곡</TabsTrigger>
						<TabsTrigger value="one">한 곡</TabsTrigger>
					</TabsList>
				</Tabs>
			</Bar>
			<div className="min-h-0 flex-1 overflow-y-auto px-6 pb-6">
				{how === "one" ? (
					<One plan={plan} run={run} />
				) : (
					<div className="mx-auto max-w-6xl pt-1">
						<div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
							{SLOTS.map((s) => {
								const full = has(s.kind);
								const I = s.icon;
								return (
									<section
										key={s.kind}
										aria-label={s.name}
										onDragOver={(e) => {
											e.preventDefault();
											setOver(s.kind);
										}}
										onDragLeave={() => setOver(null)}
										onDrop={(e) => {
											e.preventDefault();
											setOver(null);
											const txt = [...e.dataTransfer.files]
												.map((f) => f.name)
												.filter((n) => n.toLowerCase().endsWith(".txt"));
											if (txt.length) void run(api.hint(s.kind, txt));
										}}
										className={`flex min-h-44 flex-col rounded-2xl p-4 transition-colors ${over === s.kind ? "bg-primary/10 ring-primary ring-2" : full ? "bg-muted/60" : "border-input bg-muted/20 border-2 border-dashed"}`}
									>
										<div className="flex items-center gap-2">
											<I
												className={`size-4 ${full ? "text-primary" : "text-muted-foreground"}`}
											/>
											<h2 className="font-semibold">{s.name}</h2>
											{full && (
												<Button
													variant="ghost"
													size="icon-xs"
													className="ml-auto"
													aria-label={`${s.name} 비우기`}
													onClick={() => run(api.empty(s.kind))}
												>
													<XIcon />
												</Button>
											)}
										</div>
										<div className="flex flex-1 flex-col justify-center py-3">
											{full ? (
												<>
													<span className="text-xl font-semibold tabular-nums">
														{s.unit(count(s.kind))}
													</span>
													<span className="text-muted-foreground truncate text-[13px]">
														{names(s.kind)}
													</span>
												</>
											) : (
												<>
													<span>여기에 끌어다 놓기</span>
													<span className="text-muted-foreground text-[13px]">
														{s.hint}
													</span>
												</>
											)}
										</div>
										<div className="flex flex-wrap gap-1.5">
											<Button
												variant="outline"
												size="sm"
												onClick={() => run(api.pick(s.kind))}
											>
												{full ? "파일 추가" : "파일 선택"}
											</Button>
											{s.paste && (
												<Button
													variant="ghost"
													size="sm"
													onClick={() => setPaste(s.paste ?? null)}
												>
													붙여넣기
												</Button>
											)}
										</div>
									</section>
								);
							})}
						</div>
						{plan.refused.length > 0 && (
							<div className="border-warn/30 bg-warn/5 mt-4 flex flex-col gap-1 rounded-2xl border px-4 py-3">
								{plan.refused.map((r) => (
									<span key={r.name} className="flex items-center gap-3">
										<CircleAlertIcon className="text-warn size-4 shrink-0" />
										<strong className="font-medium">{r.name}</strong>
										<span className="text-muted-foreground">{r.why}</span>
									</span>
								))}
							</div>
						)}
						{(has("list") || plan.songs.length > 0) &&
							unused.map((f) => (
								<div
									key={f.id}
									className="border-warn/30 bg-warn/5 mt-4 flex flex-wrap items-center gap-x-3 gap-y-2 rounded-2xl border px-4 py-3"
								>
									<CircleAlertIcon className="text-warn size-4" />
									<span className="flex-1">
										<strong className="font-medium">{f.name}</strong>
										<span className="text-muted-foreground">
											는 어느 곡의 {kindWord[f.kind]}인가요?
										</span>
									</span>
									<NativeSelect
										aria-label={`${f.name}의 곡`}
										defaultValue=""
										onChange={(e) => run(api.assign(f.id, e.target.value))}
									>
										<NativeSelectOption value="" disabled>
											곡 선택
										</NativeSelectOption>
										{plan.songs.map((s) => (
											<NativeSelectOption key={s.key} value={s.key}>
												{s.title} - {s.artist}
											</NativeSelectOption>
										))}
									</NativeSelect>
								</div>
							))}
						{(has("list") || plan.songs.length > 0) && (
							<div className="mt-5">
								<div className="mb-2 flex flex-wrap items-center gap-x-4 gap-y-2">
									<Tabs value={only} onValueChange={setOnly}>
										<TabsList>
											<TabsTrigger value="all">
												전체 {plan.songs.length}
											</TabsTrigger>
											{sorted && (
												<TabsTrigger value="decide">정할 것 {open}</TabsTrigger>
											)}
											<TabsTrigger value="bad">
												확인 필요 {wrong.length}
											</TabsTrigger>
										</TabsList>
									</Tabs>
									{plan.summary && (
										<span className="text-muted-foreground tabular-nums">
											{plan.summary}
										</span>
									)}
								</div>
								<Table>
									<TableHeader>
										<TableRow>
											<TableHead>곡</TableHead>
											<TableHead className="max-md:hidden">앨범</TableHead>
											<TableHead className="w-16 max-sm:hidden">길이</TableHead>
											<TableHead>노래</TableHead>
											<TableHead className="w-24">앨범아트</TableHead>
											<TableHead>가사</TableHead>
											<TableHead className="w-px" />
										</TableRow>
									</TableHeader>
									<TableBody>
										{rows.map((s) => (
											<TableRow key={s.key}>
												<TableCell className="whitespace-normal">
													<div className="font-medium">{s.title}</div>
													<div className="text-muted-foreground text-[13px]">
														{s.artist}
													</div>
													<Sorting song={s} run={run} />
													{s.problems.map((p) => (
														<div
															key={p}
															className="text-warn mt-0.5 flex items-center gap-1.5 text-[13px] font-medium"
														>
															<CircleAlertIcon className="size-3.5 shrink-0" />
															{p}
														</div>
													))}
												</TableCell>
												<TableCell className="text-muted-foreground max-md:hidden">
													{s.album}
												</TableCell>
												<TableCell className="tabular-nums max-sm:hidden">
													{s.length}
												</TableCell>
												<TableCell>
													{!has("mp3") ? (
														<Wait />
													) : s.kind === "same" || s.kind === "skip" ? (
														<Wait />
													) : s.mp3 ? (
														<>
															<Ok />
															{s.quality && (
																<div className="text-muted-foreground mt-0.5 text-[13px]">
																	{s.quality}
																</div>
															)}
															{s.rate && (
																<div className="text-muted-foreground mt-0.5 text-[13px]">
																	{s.rate}
																</div>
															)}
														</>
													) : (
														<Missing />
													)}
												</TableCell>
												<TableCell>
													{!isNew(s) ? (
														<Wait />
													) : s.libraryArt ? (
														<span className="text-muted-foreground text-[13px]">
															보관함 그림
														</span>
													) : !has("art") ? (
														<Wait />
													) : s.art ? (
														<Ok />
													) : (
														<Missing />
													)}
												</TableCell>
												<TableCell>
													{!isNew(s) || !has("lyrics") ? (
														<Wait />
													) : s.lyrics ? (
														<Ok />
													) : (
														<span className="text-warn flex items-center gap-1.5 font-medium">
															<CircleAlertIcon className="size-4 shrink-0" />
															없음
															<Button
																variant="outline"
																size="sm"
																onClick={() => setPaste("lyrics")}
															>
																붙여넣기
															</Button>
														</span>
													)}
												</TableCell>
												<TableCell>
													{s.problems.length > 0 && s.kind !== "replace" && (
														<Button
															variant="ghost"
															size="sm"
															onClick={() => run(api.leave(s.key))}
														>
															제외
														</Button>
													)}
												</TableCell>
											</TableRow>
										))}
									</TableBody>
								</Table>
								{rows.length === 0 && (
									<p className="text-muted-foreground py-10 text-center">
										확인할 곡이 없어요
									</p>
								)}
							</div>
						)}
					</div>
				)}
			</div>
			<footer className="flex shrink-0 items-center gap-2 border-t px-6 py-3">
				<span
					role="status"
					className={
						wrong.length && !missing.length
							? "text-warn font-medium"
							: "text-muted-foreground"
					}
				>
					{message}
					{plan.checking && (
						<span className="text-muted-foreground ml-3 tabular-nums">
							가수 확인 중 {plan.checking.done}/{plan.checking.total}
						</span>
					)}
					{!plan.checking && (plan.unchecked ?? 0) > 0 && (
						<span className="text-muted-foreground ml-3">
							확인하지 못한 가수 {plan.unchecked}명
							<Button
								variant="ghost"
								size="xs"
								className="ml-1"
								onClick={() => run(api.recheck())}
							>
								다시 확인
							</Button>
						</span>
					)}
				</span>
				<div className="ml-auto flex gap-2">
					<Button variant="ghost" onClick={back}>
						취소
					</Button>
					<Button
						disabled={!ready}
						onClick={() => (plan.checking ? setEarly(true) : void go())}
					>
						{label}
					</Button>
				</div>
			</footer>
			<Dialog open={early} onOpenChange={setEarly}>
				<DialogContent className="sm:max-w-md">
					<DialogHeader>
						<DialogTitle>
							가수 확인이 아직 안 끝났어요. 그대로 시작할까요?
						</DialogTitle>
						<DialogDescription>
							확인하지 못한 가수는 처음 보는 가수로 넣어요.
						</DialogDescription>
					</DialogHeader>
					<DialogFooter>
						<Button variant="outline" onClick={() => setEarly(false)}>
							기다리기
						</Button>
						<Button
							onClick={() => {
								setEarly(false);
								void go();
							}}
						>
							그대로 시작
						</Button>
					</DialogFooter>
				</DialogContent>
			</Dialog>
			<PasteDialog
				kind={paste}
				close={() => setPaste(null)}
				apply={(kind, text) => run(api.paste(kind, text))}
			/>
		</>
	);
}

/** 새 곡으로 넣는 줄(보관함이 닫혀 갈래가 없을 때도). */
const isNew = (s: Planned) =>
	!s.kind || s.kind === "new" || s.kind === "decide";

const KIND: Record<string, string> = {
	replace: "mp3만 바꾸기",
	same: "이미 있어요",
	skip: "넣지 않아요",
};

/** 줄의 갈래, 표기 바꾸기, 정할 것, 알림. */
function Sorting({
	song: s,
	run,
}: {
	song: Planned;
	run: (w: Promise<Plan>) => Promise<void>;
}) {
	return (
		<>
			{s.kind && KIND[s.kind] && (
				<div className="text-primary mt-0.5 text-[13px] font-medium">
					{KIND[s.kind]}
				</div>
			)}
			{s.notes?.map((n) => (
				<div key={n} className="text-muted-foreground mt-0.5 text-[13px]">
					{n}
				</div>
			))}
			{s.renames?.map((r) => (
				<div
					key={r.id}
					className="text-muted-foreground mt-0.5 flex flex-wrap items-center gap-x-2 text-[13px]"
				>
					<span className={r.kept ? "line-through" : ""}>
						{r.before} → {r.after}
					</span>
					<Button
						variant="ghost"
						size="xs"
						onClick={() => run(api.keep(r.id, !r.kept))}
					>
						{r.kept ? "바꾸기" : "그대로 두기"}
					</Button>
				</div>
			))}
			{s.questions?.map((q) => (
				<div key={q.id} className="mt-1 flex flex-col gap-1">
					<span
						className={`text-[13px] ${q.blocking && q.answer === null ? "text-warn font-medium" : "text-muted-foreground"}`}
					>
						{q.text}
					</span>
					<div className="flex flex-wrap gap-1.5">
						{q.options.map((o) => (
							<Button
								key={o.value}
								size="xs"
								variant={q.answer === o.value ? "default" : "outline"}
								aria-pressed={q.answer === o.value}
								onClick={() =>
									run(api.decide(q.id, q.answer === o.value ? null : o.value))
								}
							>
								{o.label}
							</Button>
						))}
					</div>
				</div>
			))}
		</>
	);
}

const Missing = () => (
	<span className="text-warn flex items-center gap-1.5 font-medium">
		<CircleAlertIcon className="size-4 shrink-0" />
		없음
	</span>
);

function PasteDialog({
	kind,
	close,
	apply,
}: {
	kind: "list" | "lyrics" | null;
	close: () => void;
	apply: (kind: "list" | "lyrics", text: string) => void;
}) {
	const [text, setText] = useState("");
	return (
		<Dialog open={kind !== null} onOpenChange={(o) => !o && close()}>
			<DialogContent className="sm:max-w-xl">
				<DialogHeader>
					<DialogTitle>
						{kind === "lyrics" ? "가사 붙여넣기" : "곡 정보 붙여넣기"}
					</DialogTitle>
					<DialogDescription>
						{kind === "lyrics"
							? "곡마다 첫 줄에 [곡명/가수]를 적으면 여러 곡을 한 번에 나눠요."
							: "한 줄에 한 곡. 곡명/가수//앨범///분:초"}
					</DialogDescription>
				</DialogHeader>
				<Textarea
					aria-label="붙여넣는 칸"
					className="h-64 leading-6"
					value={text}
					onChange={(e) => setText(e.target.value)}
				/>
				<DialogFooter>
					<Button
						variant="outline"
						onClick={() => {
							setText("");
							close();
						}}
					>
						취소
					</Button>
					<Button
						disabled={!text.trim() || kind === null}
						onClick={() => {
							if (kind) apply(kind, text);
							setText("");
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

/** 한 곡 추가: 네 칸과 가사, mp3와 앨범아트 파일. */
function One({
	plan,
	run,
}: {
	plan: Plan;
	run: (w: Promise<Plan>) => Promise<void>;
}) {
	const [v, setV] = useState<OneSong>({
		title: "",
		artist: "",
		album: "",
		length: "",
		source: "애플",
		lyrics: "",
	});
	const set = (k: keyof OneSong) => (e: { target: { value: string } }) =>
		setV({ ...v, [k]: e.target.value });
	const last = (k: FileKind) =>
		plan.files.filter((f) => f.kind === k).at(-1)?.name;
	return (
		<div className="mx-auto grid max-w-3xl gap-6 pt-4 sm:grid-cols-[180px_1fr]">
			<div className="flex flex-col gap-3">
				<button
					type="button"
					onClick={() => run(api.pick("art"))}
					className="bg-muted/60 hover:bg-muted text-muted-foreground focus-visible:ring-ring relative flex aspect-square flex-col items-center justify-center gap-2 overflow-hidden rounded-2xl border border-dashed px-3 text-center text-[13px] outline-none focus-visible:ring-2"
				>
					<ImageIcon className="size-5" />
					{last("art") ?? "앨범아트"}
				</button>
				<Button
					variant="outline"
					className="rounded-full"
					onClick={() => run(api.pick("mp3"))}
				>
					<FileAudioIcon data-icon="inline-start" />
					{last("mp3") ?? "mp3 선택"}
				</Button>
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
							placeholder="4:23"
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
						placeholder="연주곡이면 비워 두세요"
					/>
				</Field>
				<div className="col-span-2 flex justify-end">
					<Button
						variant="outline"
						disabled={
							!v.title.trim() ||
							!v.artist.trim() ||
							!v.album.trim() ||
							!v.length.trim()
						}
						onClick={async () => {
							await run(api.one(v));
							setV({ ...v, title: "", lyrics: "", length: "" });
						}}
					>
						목록에 넣기
					</Button>
				</div>
			</div>
		</div>
	);
}
