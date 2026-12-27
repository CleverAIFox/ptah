import { useCallback, useEffect, useState } from "react";
import { api, type Change, type Edit, type Song } from "../api";
import { clock, pieces } from "../lyrics";
import { useJob } from "../useJob";

type View = "song" | "words" | "label";

/** 가사 확인. 고친 말은 색과 ✓, "원래 ○○"로 보이고 어디서나 되돌린다(ADR-0004). */
export function Review() {
	const [view, setView] = useState<View>("song");
	const [songs, setSongs] = useState<Song[]>([]);
	const [changes, setChanges] = useState<Change[]>([]);
	const [error, setError] = useState("");
	const load = useCallback(() => {
		api.songs().then(setSongs, (e: Error) => setError(e.message));
		api.changes().then(setChanges, (e: Error) => setError(e.message));
	}, []);
	const undo = useJob(load);
	useEffect(load, [load]);

	const keep = (word: string) => undo.begin(() => api.keep(word));
	const tab = (name: View, label: string) => (
		<button
			type="button"
			className="button secondary"
			aria-current={view === name ? "page" : undefined}
			onClick={() => setView(name)}
		>
			{label}
		</button>
	);
	return (
		<>
			<nav className="tabs">
				{tab("song", "곡마다")}
				{tab("words", `바뀐 말 ${changes.length}`)}
				{tab("label", "골든셋 답하기")}
			</nav>
			{(error || undo.error) && <p className="error">{error || undo.error}</p>}
			{undo.job && undo.job.command === "undo" && (
				<p className="notice" aria-live="polite">
					{undo.running
						? "되돌리고 mp3를 다시 쓰는 중…"
						: (undo.job.lines.at(-1) ?? "")}
				</p>
			)}
			{view === "song" && (
				<BySong
					songs={songs.filter((s) => s.made)}
					keep={keep}
					busy={undo.running}
				/>
			)}
			{view === "words" && (
				<ByWord changes={changes} keep={keep} busy={undo.running} />
			)}
			{view === "label" && <Label />}
		</>
	);
}

function BySong({
	songs,
	keep,
	busy,
}: {
	songs: Song[];
	keep: (w: string) => void;
	busy: boolean;
}) {
	const [pick, setPick] = useState<number | null>(null);
	const [edits, setEdits] = useState<Edit[]>([]);
	const [side, setSide] = useState(false);
	const song = songs.find((s) => s.id === pick) ?? songs[0];
	useEffect(() => {
		if (song) api.edits(song.id).then(setEdits, () => setEdits([]));
	}, [song]);
	if (!song) return <main className="card">다듬은 곡이 아직 없어요.</main>;
	const applied = edits.filter((e) => e.applied);
	const lines = song.lyrics.split("\n");
	return (
		<main className="split">
			<section className="side">
				{songs.map((s) => (
					<button
						key={s.id}
						type="button"
						className="item"
						aria-current={s.id === song.id ? "true" : undefined}
						onClick={() => setPick(s.id)}
					>
						<span className="item-title">{s.title}</span>
						<span className="muted">
							{s.edits ? `✓ ${s.edits}곳 고침` : "✓ 고친 곳 없음"}
						</span>
					</button>
				))}
			</section>
			<section className="card review">
				<div className="lyrics">
					<h1>{song.title}</h1>
					<span className="muted">
						{song.artist} · {song.album} · {clock(song.seconds)}
					</span>
					<div className={side ? "columns" : ""}>
						{side && <pre className="raw">{song.raw}</pre>}
						<div>
							{lines.map((line, no) => (
								// biome-ignore lint/suspicious/noArrayIndexKey: 줄 번호가 곧 자리다
								<div key={no} className={line ? "line" : "gap"}>
									{pieces(
										line,
										applied.filter((e) => e.line === no + 1),
									).map((p, i) =>
										p.was ? (
											// biome-ignore lint/suspicious/noArrayIndexKey: 한 줄 안의 순서다
											<mark key={i} className="fixed" title={`원래 ${p.was}`}>
												✓ {p.text}
											</mark>
										) : (
											// biome-ignore lint/suspicious/noArrayIndexKey: 한 줄 안의 순서다
											<span key={i}>{p.text}</span>
										),
									)}
								</div>
							))}
						</div>
					</div>
					<button
						type="button"
						className="button secondary"
						onClick={() => setSide(!side)}
					>
						{side ? "고친 것만 보기" : "원본과 나란히 보기"}
					</button>
				</div>
				<div className="edits">
					<h2>{applied.length}곳 고쳤어요</h2>
					{applied.map((e) => (
						<div key={`${e.line}-${e.before}`} className="edit">
							<span>
								<strong>{e.after}</strong>
								<span className="muted">원래 {e.before}</span>
								{e.verdict === "모름" && (
									<span className="warn">판정자가 모른다고 했어요</span>
								)}
							</span>
							<button
								type="button"
								className="button secondary"
								disabled={busy}
								onClick={() => keep(e.before)}
							>
								되돌리기
							</button>
						</div>
					))}
					<p className="muted">되돌린 말은 다른 곡에서도 고치지 않아요.</p>
				</div>
			</section>
		</main>
	);
}

function ByWord({
	changes,
	keep,
	busy,
}: {
	changes: Change[];
	keep: (w: string) => void;
	busy: boolean;
}) {
	if (!changes.length) return <main className="card">바뀐 말이 없어요.</main>;
	return (
		<main className="card">
			<h1>바뀐 말</h1>
			<p className="muted">
				곡이 아니라 말끼리 모았어요. 판정자가 모른다고 한 말이 위에 있어요.
			</p>
			{changes.map((c) => (
				<div key={`${c.before}→${c.after}`} className="edit">
					<span>
						<strong>
							{c.unsure && "? "}
							{c.after}
						</strong>
						<span className="muted">
							원래 {c.before} · {c.songs}곡 · {c.where}
						</span>
					</span>
					<button
						type="button"
						className="button secondary"
						disabled={busy}
						onClick={() => keep(c.before)}
					>
						되돌리기
					</button>
				</div>
			))}
		</main>
	);
}

/** 짝을 하나씩 보여 주고 키 하나로 답한다. o는 맞음, x는 틀림, Enter는 건너뛰기. */
function Label() {
	const [todo, setTodo] = useState<Change[]>([]);
	const [total, setTotal] = useState<number | null>(null);
	const [error, setError] = useState("");
	useEffect(() => {
		api.toLabel().then(setTodo, (e: Error) => setError(e.message));
	}, []);
	const now = todo[0];
	const answer = useCallback(
		async (right: boolean | null) => {
			if (!now) return;
			try {
				if (right !== null)
					setTotal((await api.label(now.before, now.after, right)).total);
				setTodo((t) => t.slice(1));
			} catch (e) {
				setError(e instanceof Error ? e.message : String(e));
			}
		},
		[now],
	);
	useEffect(() => {
		const key = (e: KeyboardEvent) => {
			if (e.key === "o") answer(true);
			else if (e.key === "x") answer(false);
			else if (e.key === "Enter") answer(null);
		};
		window.addEventListener("keydown", key);
		return () => window.removeEventListener("keydown", key);
	}, [answer]);
	return (
		<main className="card narrow">
			<h1>골든셋 답하기</h1>
			{error && <p className="error">{error}</p>}
			{now ? (
				<>
					<p className="pair">
						{now.before} → <strong>{now.after}</strong>
					</p>
					<p className="muted">{now.where}</p>
					<div className="tabs">
						<button
							type="button"
							className="button primary"
							onClick={() => answer(true)}
						>
							맞음 (o)
						</button>
						<button
							type="button"
							className="button secondary"
							onClick={() => answer(false)}
						>
							틀림 (x)
						</button>
						<button
							type="button"
							className="button secondary"
							onClick={() => answer(null)}
						>
							건너뛰기 (Enter)
						</button>
					</div>
				</>
			) : (
				<p>답할 말이 없어요.</p>
			)}
			{total !== null && <p className="muted">골든셋 {total}개</p>}
		</main>
	);
}
