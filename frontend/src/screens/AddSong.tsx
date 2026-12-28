import {
	CheckIcon,
	CircleAlertIcon,
	ClipboardPasteIcon,
	FileAudioIcon,
	FilesIcon,
	FileTextIcon,
	FileXIcon,
	ImageIcon,
	ListMusicIcon,
	PlusIcon,
	SparklesIcon,
	UploadIcon,
	XIcon,
} from "lucide-react";
import { type DragEvent, useCallback, useEffect, useState } from "react";
import {
	api,
	type FileKind,
	type OneSong,
	type Picked,
	type Plan,
	type Planned,
} from "@/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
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
import { Field, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import {
	NativeSelect,
	NativeSelectOption,
} from "@/components/ui/native-select";
import {
	Table,
	TableBody,
	TableCell,
	TableHead,
	TableHeader,
	TableRow,
} from "@/components/ui/table";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { seconds } from "@/lyrics";
import { Bar, Said, useFail } from "@/parts";

type How = "many" | "one";
type Line = Omit<OneSong, "lyrics">;

const KINDS: { kind: FileKind; name: string; Icon: typeof FileAudioIcon }[] = [
	{ kind: "list", name: "노래 목록", Icon: ListMusicIcon },
	{ kind: "mp3", name: "mp3", Icon: FileAudioIcon },
	{ kind: "lyrics", name: "가사", Icon: SparklesIcon },
	{ kind: "art", name: "앨범아트", Icon: ImageIcon },
];

const ICONS: Record<FileKind, typeof FileAudioIcon> = {
	list: ListMusicIcon,
	mp3: FileAudioIcon,
	lyrics: FileTextIcon,
	art: ImageIcon,
};

/** 놓은 파일은 맥 앱의 서버가 직접 받는다. 화면은 계획의 판이 바뀔 때까지 잠깐 다시 읽는다. */
const POLL_MS = 300;
const POLL_FOR_MS = 5000;

/** 비어 있는 계획. 처음 읽기 전에 쓴다. */
const NOTHING: Plan = { version: -1, songs: [], files: [], refused: [] };

/**
 * 노래 넣기. 여러 곡은 파일을 섞어 놓거나 고르면 서버가 곡마다 짝짓는다.
 * 안 맞는 곡이 하나라도 있으면 넣기 단추를 잠근다. 한 곡은 네 칸과 가사를 적어 같은 계획에 담는다.
 */
export function Add({
	onStarted,
	onBack,
}: {
	onStarted: (command: string | null) => void;
	onBack: () => void;
}) {
	const fail = useFail();
	const [how, setHow] = useState<How>("many");
	const [plan, setPlan] = useState<Plan | null>(null);
	const [hover, setHover] = useState(false);
	const [paste, setPaste] = useState<"list" | "lyrics" | null>(null);
	const [only, setOnly] = useState<"all" | "bad">("all");
	const [fixing, setFixing] = useState<string | null>(null);
	const [busy, setBusy] = useState(false);
	const [one, setOne] = useState<OneSong>(blankOne);
	const [oneError, setOneError] = useState("");

	useEffect(() => {
		api.plan().then(setPlan, fail);
	}, [fail]);

	const run = useCallback(
		async (call: () => Promise<Plan>) => {
			setBusy(true);
			try {
				setPlan(await call());
				return true;
			} catch (e) {
				fail(e);
				return false;
			} finally {
				setBusy(false);
			}
		},
		[fail],
	);

	const dropped = async (e: DragEvent) => {
		e.preventDefault();
		setHover(false);
		const was = plan?.version;
		const until = Date.now() + POLL_FOR_MS;
		try {
			while (Date.now() < until) {
				await new Promise((r) => setTimeout(r, POLL_MS));
				const now = await api.plan();
				if (now.version !== was) {
					setPlan(now);
					return;
				}
			}
		} catch (err) {
			fail(err);
		}
	};
	const drag = {
		onDragOver: (e: DragEvent) => {
			e.preventDefault();
			setHover(true);
		},
		onDragLeave: () => setHover(false),
		onDrop: dropped,
	};

	const now = plan ?? NOTHING;
	const wrong = now.songs.filter((s) => s.problems.length > 0);
	const right = now.songs.filter((s) => s.problems.length === 0);
	const rows = only === "bad" ? wrong : [...wrong, ...right];
	const unused = now.files.filter((f) => f.unused);
	const empty =
		now.songs.length === 0 &&
		now.files.length === 0 &&
		now.refused.length === 0;
	const fix = now.songs.find((s) => s.key === fixing) ?? null;

	const ingest = async () => {
		setBusy(true);
		try {
			const { command } = await api.start("ingest");
			onStarted(command);
		} catch (e) {
			fail(e);
		} finally {
			setBusy(false);
		}
	};
	const addOne = async () => {
		if (!one.title.trim() || !one.artist.trim()) {
			setOneError("곡명과 가수를 적어 주세요.");
			return;
		}
		if (seconds(one.length) === null) {
			setOneError("길이는 4:23처럼 분:초로 적어 주세요.");
			return;
		}
		setOneError("");
		if (await run(() => api.one(one))) {
			setOne(blankOne());
			setHow("many");
		}
	};

	return (
		<>
			<Bar title="노래 넣기">
				<Tabs value={how} onValueChange={(v) => setHow(v as How)}>
					<TabsList>
						<TabsTrigger value="many">여러 곡</TabsTrigger>
						<TabsTrigger value="one">한 곡</TabsTrigger>
					</TabsList>
				</Tabs>
			</Bar>
			<div
				className={`min-h-0 flex-1 overflow-y-auto px-6 pb-6 transition-colors ${hover && !empty ? "bg-primary/5" : ""}`}
				{...drag}
			>
				{how === "one" ? (
					<div className="mx-auto max-w-3xl pt-4">
						<OneForm
							value={one}
							onChange={setOne}
							error={oneError}
							busy={busy}
							onChoose={() => run(api.choose)}
							files={now.files}
						/>
					</div>
				) : plan === null ? null : empty ? (
					<div className="mx-auto flex h-full max-w-3xl flex-col gap-4 pt-2 pb-2">
						<Empty
							className={`min-h-80 border-2 border-dashed transition-colors ${hover ? "border-primary bg-primary/5" : "bg-muted/30"}`}
						>
							<EmptyHeader>
								<EmptyMedia variant="icon">
									<UploadIcon />
								</EmptyMedia>
								<EmptyTitle>파일을 한꺼번에 놓으세요</EmptyTitle>
								<EmptyDescription>
									목록, mp3, 가사, 앨범아트를 섞어 놓아도 알아서 나눠요.
								</EmptyDescription>
							</EmptyHeader>
							<EmptyContent>
								<div className="flex flex-wrap justify-center gap-2">
									<Button disabled={busy} onClick={() => run(api.choose)}>
										<FilesIcon data-icon="inline-start" />
										파일 고르기
									</Button>
									<Button variant="outline" onClick={() => setPaste("list")}>
										<ClipboardPasteIcon data-icon="inline-start" />
										글로 붙여 넣기
									</Button>
								</div>
							</EmptyContent>
						</Empty>
					</div>
				) : (
					<div className="mx-auto max-w-4xl pt-1">
						<div className="mb-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
							{KINDS.map(({ kind, name, Icon }) => (
								<div
									key={kind}
									className="flex items-center gap-3 rounded-2xl bg-muted/60 px-4 py-3"
								>
									<Icon
										aria-hidden="true"
										className="size-4 text-muted-foreground"
									/>
									<span className="flex-1 text-[13px] text-muted-foreground">
										{name}
									</span>
									<strong className="text-lg font-semibold tabular-nums">
										{kind === "list"
											? now.songs.length
											: now.files.filter((f) => f.kind === kind).length}
									</strong>
								</div>
							))}
						</div>
						{unused.map((f) => (
							<Unused
								key={f.id}
								file={f}
								songs={now.songs}
								onAssign={(song) => run(() => api.assign(f.id, song))}
								onRemove={() => run(() => api.removeFile(f.id))}
							/>
						))}
						{now.refused.length > 0 && (
							<section
								aria-label="받지 않은 파일"
								className="mb-4 rounded-2xl border px-4 py-3"
							>
								<p className="mb-1.5 font-medium">
									받지 않은 파일 {now.refused.length}개
								</p>
								<ul className="flex flex-col gap-1 text-[13px]">
									{now.refused.map((r) => (
										<li key={r.name} className="flex items-center gap-2">
											<FileXIcon
												aria-hidden="true"
												className="size-4 shrink-0 text-muted-foreground"
											/>
											<span className="font-medium">{r.name}</span>
											<span className="text-muted-foreground">
												<Said text={r.why} />
											</span>
										</li>
									))}
								</ul>
							</section>
						)}
						<div className="mb-2 flex items-center gap-2">
							<Tabs
								value={only}
								onValueChange={(v) => setOnly(v as "all" | "bad")}
							>
								<TabsList>
									<TabsTrigger value="all">전체 {now.songs.length}</TabsTrigger>
									<TabsTrigger value="bad">안 맞음 {wrong.length}</TabsTrigger>
								</TabsList>
							</Tabs>
							<div className="ml-auto flex gap-1">
								<Button
									variant="ghost"
									size="sm"
									disabled={busy}
									onClick={() => run(api.choose)}
								>
									<PlusIcon data-icon="inline-start" />
									파일 더 넣기
								</Button>
								<Button
									variant="ghost"
									size="sm"
									onClick={() => setPaste("list")}
								>
									<ClipboardPasteIcon data-icon="inline-start" />
									<span className="max-sm:hidden">글로 붙여 넣기</span>
								</Button>
							</div>
						</div>
						<Table>
							<TableHeader>
								<TableRow>
									<TableHead>곡</TableHead>
									<TableHead className="max-md:hidden">앨범</TableHead>
									<TableHead className="max-sm:hidden">길이</TableHead>
									<TableHead>확인</TableHead>
									<TableHead className="w-px">
										<span className="sr-only">고치기와 빼기</span>
									</TableHead>
								</TableRow>
							</TableHeader>
							<TableBody>
								{rows.map((s) => (
									<Row
										key={s.key}
										song={s}
										busy={busy}
										onFix={() => setFixing(s.key)}
										onRemove={() => run(() => api.removeSong(s.key))}
									/>
								))}
							</TableBody>
						</Table>
						{rows.length === 0 && (
							<p className="py-10 text-center text-muted-foreground">
								{only === "bad"
									? "안 맞는 곡이 없어요"
									: "아직 곡이 없어요. 노래 목록을 넣어 주세요"}
							</p>
						)}
					</div>
				)}
			</div>
			{(how === "one" || !empty) && (
				<footer className="flex shrink-0 items-center gap-2 border-t px-6 py-3">
					{how === "many" && (
						<span
							role="status"
							className={
								wrong.length
									? "flex items-center gap-1.5 font-medium text-warn"
									: "flex items-center gap-1.5 text-muted-foreground"
							}
						>
							{wrong.length ? (
								<>
									<CircleAlertIcon aria-hidden="true" className="size-4" />
									{wrong.length}곡이 안 맞아요. 아직 넣지 않았어요
								</>
							) : now.songs.length ? (
								<>
									<CheckIcon aria-hidden="true" className="size-4" />
									모두 맞아요
								</>
							) : null}
						</span>
					)}
					<div className="ml-auto flex gap-2">
						{how === "many" && (
							<Button
								variant="ghost"
								disabled={busy}
								onClick={() => run(api.clear)}
							>
								비우기
							</Button>
						)}
						<Button variant="ghost" onClick={onBack}>
							취소
						</Button>
						{how === "many" ? (
							<Button
								disabled={busy || wrong.length > 0 || now.songs.length === 0}
								onClick={ingest}
							>
								{now.songs.length}곡 넣기
							</Button>
						) : (
							<Button disabled={busy} onClick={addOne}>
								담기
							</Button>
						)}
					</div>
				</footer>
			)}
			<Paste
				kind={paste}
				setKind={setPaste}
				onPaste={async (kind, text) => {
					const ok = await run(() => api.paste(kind, text));
					if (ok) setPaste(null);
					return ok;
				}}
			/>
			<Fix
				key={fixing ?? ""}
				song={fix}
				unused={unused}
				busy={busy}
				onClose={() => setFixing(null)}
				onSave={async (line) => {
					if (fix && (await run(() => api.fix(fix.key, line)))) setFixing(null);
				}}
				onAssign={(file) => fix && run(() => api.assign(file, fix.key))}
			/>
		</>
	);
}

function blankOne(): OneSong {
	return {
		title: "",
		artist: "",
		album: "",
		length: "",
		source: "애플",
		lyrics: "",
	};
}

/** 대조표의 한 줄. 안 맞으면 까닭마다 한 줄씩 적고 고치기와 빼기를 둔다. */
function Row({
	song,
	busy,
	onFix,
	onRemove,
}: {
	song: Planned;
	busy: boolean;
	onFix: () => void;
	onRemove: () => void;
}) {
	const bad = song.problems.length > 0;
	return (
		<TableRow>
			<TableCell>
				<div className="font-medium">{song.title || "곡명 없음"}</div>
				<div className="text-[13px] text-muted-foreground">{song.artist}</div>
			</TableCell>
			<TableCell className="text-muted-foreground max-md:hidden">
				{song.album}
			</TableCell>
			<TableCell className="tabular-nums max-sm:hidden">
				{song.length}
			</TableCell>
			<TableCell className="whitespace-normal">
				{bad ? (
					<ul className="flex flex-col gap-1">
						{song.problems.map((p) => (
							<li
								key={p}
								className="flex items-center gap-1.5 font-medium text-warn"
							>
								<CircleAlertIcon
									aria-hidden="true"
									className="size-4 shrink-0"
								/>
								<span>
									<Said text={p} />
								</span>
							</li>
						))}
					</ul>
				) : (
					<span className="flex items-center gap-1.5 text-muted-foreground">
						<CheckIcon aria-hidden="true" className="size-4" />
						맞아요
					</span>
				)}
				{song.exists && (
					<Badge variant="secondary" className="mt-1">
						보관함에 있는 곡을 고쳐요
					</Badge>
				)}
			</TableCell>
			<TableCell>
				<div className="flex justify-end gap-1">
					{bad && (
						<Button variant="outline" size="sm" disabled={busy} onClick={onFix}>
							고치기
						</Button>
					)}
					{bad ? (
						<Button
							variant="ghost"
							size="sm"
							disabled={busy}
							onClick={onRemove}
						>
							빼기
						</Button>
					) : (
						<Button
							variant="ghost"
							size="icon-sm"
							aria-label={`${song.title} 빼기`}
							disabled={busy}
							onClick={onRemove}
						>
							<XIcon />
						</Button>
					)}
				</div>
			</TableCell>
		</TableRow>
	);
}

/** 어느 곡에도 짝지어지지 않은 파일. 곡을 고르게 한다. */
function Unused({
	file,
	songs,
	onAssign,
	onRemove,
}: {
	file: Picked;
	songs: Planned[];
	onAssign: (song: string) => void;
	onRemove: () => void;
}) {
	const Icon = ICONS[file.kind];
	return (
		<div className="mb-3 flex flex-wrap items-center gap-x-3 gap-y-2 rounded-2xl border border-warn/30 bg-warn/5 px-4 py-3">
			<CircleAlertIcon aria-hidden="true" className="size-4 text-warn" />
			<Icon aria-hidden="true" className="size-4 text-muted-foreground" />
			<span className="flex-1">
				<strong className="font-medium">{file.name}</strong>
				<span className="text-muted-foreground"> · 어느 곡의 파일인가요?</span>
			</span>
			<NativeSelect
				aria-label={`${file.name}의 곡`}
				value=""
				onChange={(e) => e.target.value && onAssign(e.target.value)}
			>
				<NativeSelectOption value="" disabled>
					곡 고르기
				</NativeSelectOption>
				{songs.map((s) => (
					<NativeSelectOption key={s.key} value={s.key}>
						{s.title} · {s.artist}
					</NativeSelectOption>
				))}
			</NativeSelect>
			<Button variant="ghost" size="sm" onClick={onRemove}>
				빼기
			</Button>
		</div>
	);
}

/** 한 곡 넣기. 곡명, 가수, 앨범, 길이와 출처, 붙여 넣은 가사. mp3와 앨범아트는 고르거나 놓는다. */
function OneForm({
	value,
	onChange,
	error,
	busy,
	onChoose,
	files,
}: {
	value: OneSong;
	onChange: (v: OneSong) => void;
	error: string;
	busy: boolean;
	onChoose: () => void;
	files: Picked[];
}) {
	const set = (patch: Partial<OneSong>) => onChange({ ...value, ...patch });
	const loose = files.filter(
		(f) => f.unused && (f.kind === "mp3" || f.kind === "art"),
	);
	return (
		<div className="grid gap-6 sm:grid-cols-[180px_1fr]">
			<div className="flex flex-col gap-3">
				<div className="flex aspect-square flex-col items-center justify-center gap-2 rounded-2xl border border-dashed bg-muted/60 p-3 text-center text-[13px] text-muted-foreground">
					<UploadIcon aria-hidden="true" className="size-5" />
					mp3와 앨범아트를 여기에 놓으세요
				</div>
				<Button variant="outline" disabled={busy} onClick={onChoose}>
					<FilesIcon data-icon="inline-start" />
					파일 고르기
				</Button>
				{loose.length > 0 && (
					<ul className="flex flex-col gap-1 text-[13px]">
						{loose.map((f) => {
							const Icon = ICONS[f.kind];
							return (
								<li key={f.id} className="flex items-center gap-1.5 truncate">
									<Icon aria-hidden="true" className="size-4 shrink-0" />
									{f.name}
								</li>
							);
						})}
					</ul>
				)}
			</div>
			<div className="grid grid-cols-2 gap-x-3 gap-y-4">
				<LineFields value={value} onChange={(line) => set(line)} id="one" />
				<Field className="col-span-2">
					<FieldLabel htmlFor="one-lyrics">가사</FieldLabel>
					<Textarea
						id="one-lyrics"
						className="h-52 leading-6"
						placeholder="붙여 넣으세요. 비워 두면 txt를 고르거나 연주곡이에요"
						value={value.lyrics}
						onChange={(e) => set({ lyrics: e.target.value })}
					/>
				</Field>
				<p className="col-span-2 text-[13px] text-muted-foreground">
					담은 곡은 여러 곡 칸에서 짝을 확인한 뒤 넣어요.
				</p>
				{error && (
					<p
						role="alert"
						className="col-span-2 flex items-center gap-2 font-medium text-destructive"
					>
						<CircleAlertIcon aria-hidden="true" className="size-4 shrink-0" />
						{error}
					</p>
				)}
			</div>
		</div>
	);
}

/** 곡명, 가수, 앨범, 길이, 출처 칸. 한 곡 넣기와 고치기가 같이 쓴다. */
function LineFields({
	value,
	onChange,
	id,
}: {
	value: Line;
	onChange: (patch: Partial<Line>) => void;
	id: string;
}) {
	return (
		<>
			<Field>
				<FieldLabel htmlFor={`${id}-title`}>곡명</FieldLabel>
				<Input
					id={`${id}-title`}
					value={value.title}
					onChange={(e) => onChange({ title: e.target.value })}
				/>
			</Field>
			<Field>
				<FieldLabel htmlFor={`${id}-artist`}>가수</FieldLabel>
				<Input
					id={`${id}-artist`}
					value={value.artist}
					onChange={(e) => onChange({ artist: e.target.value })}
				/>
			</Field>
			<div className="col-span-2 grid grid-cols-[1fr_88px_96px] gap-3">
				<Field>
					<FieldLabel htmlFor={`${id}-album`}>앨범</FieldLabel>
					<Input
						id={`${id}-album`}
						value={value.album}
						onChange={(e) => onChange({ album: e.target.value })}
					/>
				</Field>
				<Field>
					<FieldLabel htmlFor={`${id}-length`}>길이</FieldLabel>
					<Input
						id={`${id}-length`}
						className="tabular-nums"
						placeholder="4:23"
						value={value.length}
						onChange={(e) => onChange({ length: e.target.value })}
					/>
				</Field>
				<Field>
					<FieldLabel htmlFor={`${id}-source`}>출처</FieldLabel>
					<NativeSelect
						id={`${id}-source`}
						className="w-full"
						value={value.source}
						onChange={(e) =>
							onChange({ source: e.target.value as Line["source"] })
						}
					>
						<NativeSelectOption value="애플">애플</NativeSelectOption>
						<NativeSelectOption value="벅스">벅스</NativeSelectOption>
					</NativeSelect>
				</Field>
			</div>
		</>
	);
}

/** 안 맞는 곡 고치기. 칸을 고치거나 짝이 없는 파일을 붙인다. */
function Fix({
	song,
	unused,
	busy,
	onClose,
	onSave,
	onAssign,
}: {
	song: Planned | null;
	unused: Picked[];
	busy: boolean;
	onClose: () => void;
	onSave: (line: Line) => void;
	onAssign: (file: string) => void;
}) {
	// 고치기를 열 때마다 새로 만든다(key). 파일을 붙여 계획이 바뀌어도 적던 칸은 그대로다
	const [line, setLine] = useState<Line | null>(
		() =>
			song && {
				title: song.title,
				artist: song.artist,
				album: song.album,
				length: song.length,
				source: song.source,
			},
	);
	return (
		<Dialog open={song !== null} onOpenChange={(o) => !o && onClose()}>
			<DialogContent className="sm:max-w-xl">
				<DialogHeader>
					<DialogTitle>안 맞는 곡 고치기</DialogTitle>
					<DialogDescription>
						칸을 고치거나, 짝이 없는 파일을 이 곡에 붙여요.
					</DialogDescription>
				</DialogHeader>
				{song && (
					<ul className="flex flex-col gap-1">
						{song.problems.map((p) => (
							<li
								key={p}
								className="flex items-center gap-1.5 font-medium text-warn"
							>
								<CircleAlertIcon
									aria-hidden="true"
									className="size-4 shrink-0"
								/>
								<span>
									<Said text={p} />
								</span>
							</li>
						))}
					</ul>
				)}
				{line && (
					<div className="grid grid-cols-2 gap-x-3 gap-y-4">
						<LineFields
							value={line}
							onChange={(patch) => setLine({ ...line, ...patch })}
							id="fix"
						/>
					</div>
				)}
				{unused.length > 0 && (
					<Field>
						<FieldLabel htmlFor="fix-file">짝이 없는 파일 붙이기</FieldLabel>
						<NativeSelect
							id="fix-file"
							className="w-full"
							value=""
							onChange={(e) => e.target.value && onAssign(e.target.value)}
						>
							<NativeSelectOption value="" disabled>
								파일 고르기
							</NativeSelectOption>
							{unused.map((f) => (
								<NativeSelectOption key={f.id} value={f.id}>
									{f.name}
								</NativeSelectOption>
							))}
						</NativeSelect>
					</Field>
				)}
				<DialogFooter>
					<Button variant="outline" onClick={onClose}>
						취소
					</Button>
					<Button disabled={busy || !line} onClick={() => line && onSave(line)}>
						고치기
					</Button>
				</DialogFooter>
			</DialogContent>
		</Dialog>
	);
}

/** 글로 붙여 넣기. 노래 목록은 한 줄에 한 곡, 가사는 곡마다 첫 줄에 [곡명/가수]. */
function Paste({
	kind,
	setKind,
	onPaste,
}: {
	kind: "list" | "lyrics" | null;
	setKind: (k: "list" | "lyrics" | null) => void;
	/** 담았으면 참 */
	onPaste: (kind: "list" | "lyrics", text: string) => Promise<boolean>;
}) {
	const [text, setText] = useState({ list: "", lyrics: "" });
	const now = kind ?? "list";
	return (
		<Dialog open={kind !== null} onOpenChange={(o) => !o && setKind(null)}>
			<DialogContent className="sm:max-w-xl">
				<DialogHeader>
					<DialogTitle>글로 붙여 넣기</DialogTitle>
					<DialogDescription>
						{now === "lyrics"
							? "곡마다 첫 줄에 [곡명/가수]를 적으면 나눠서 담아요."
							: "한 줄에 한 곡. 곡명/가수//앨범///분:초 (벅스에서 옮긴 곡은 끝에 ////벅스)"}
					</DialogDescription>
				</DialogHeader>
				<Tabs
					value={now}
					onValueChange={(v) => setKind(v as "list" | "lyrics")}
				>
					<TabsList>
						<TabsTrigger value="list">노래 목록</TabsTrigger>
						<TabsTrigger value="lyrics">가사</TabsTrigger>
					</TabsList>
				</Tabs>
				<Textarea
					aria-label="붙여 넣는 칸"
					className="h-60 leading-6"
					placeholder={
						now === "lyrics"
							? "[곡명/가수]\n첫 줄 가사\n둘째 줄 가사"
							: "곡명/가수//앨범///4:23"
					}
					value={text[now]}
					onChange={(e) => setText({ ...text, [now]: e.target.value })}
				/>
				<DialogFooter>
					<Button variant="outline" onClick={() => setKind(null)}>
						취소
					</Button>
					<Button
						disabled={!text[now].trim()}
						onClick={async () => {
							if (await onPaste(now, text[now]))
								setText({ ...text, [now]: "" });
						}}
					>
						담기
					</Button>
				</DialogFooter>
			</DialogContent>
		</Dialog>
	);
}
