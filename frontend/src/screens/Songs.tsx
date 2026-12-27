import { useCallback, useEffect, useState } from "react";
import { api, type Folders, type Song } from "../api";
import { useJob } from "../useJob";

/** 곡이 왜 볼 것인지. 없으면 다 된 곡이다. */
export function why(song: Song): string | null {
	if (!song.verified) return "! 확인 도장을 기다려요";
	if (!song.made) return "! 가사를 아직 다듬지 않았어요";
	if (song.unsure) return `? 판정자가 모른다고 한 말 ${song.unsure}개`;
	return null;
}

function done(song: Song): string {
	return song.edits ? `✓ ${song.edits}곳 고침` : "✓ 고친 곳 없음";
}

/** 곡 목록. 볼 것이 위, 버튼 하나로 노래raw에서 완성까지 돌린다. */
export function Songs() {
	const [songs, setSongs] = useState<Song[]>([]);
	const [where, setWhere] = useState<Folders | null>(null);
	const [message, setMessage] = useState("");
	const load = useCallback(() => {
		api.songs().then(setSongs, (e: Error) => setMessage(e.message));
		api.folders().then(setWhere, (e: Error) => setMessage(e.message));
	}, []);
	const { job, running, error, begin } = useJob(load);
	useEffect(load, [load]);

	const choose = async (which: keyof Folders) => {
		if (!where) return;
		const label =
			which === "raw"
				? "가져올 곳(노래raw)을 고르세요"
				: "완성할 곳(노래)을 고르세요";
		const { path } = await api.chooseFolder(label);
		if (!path) return;
		try {
			setWhere(await api.setFolders({ ...where, [which]: path }));
			setMessage("");
		} catch (e) {
			setMessage(e instanceof Error ? e.message : String(e));
		}
	};

	const look = songs.filter((s) => why(s));
	const finished = songs.filter((s) => !why(s));
	return (
		<main className="split">
			<section className="side">
				<h2>볼 것 {look.length}</h2>
				{look.map((s) => (
					<div key={s.id} className="item">
						<span className="item-title">{s.title}</span>
						<span className="warn">{why(s)}</span>
					</div>
				))}
				<h2>완성 {finished.length}</h2>
				{finished.map((s) => (
					<div key={s.id} className="item">
						<span className="item-title">{s.title}</span>
						<span className="muted">{done(s)}</span>
					</div>
				))}
			</section>
			<section className="card">
				<h1>노래raw에서 완성까지</h1>
				<p className="muted">
					넣기, 가사 다듬기, 판정, mp3를 이어서 합니다. 확인 도장이 없는 곡은
					가사로 넘어가지 않아요.
				</p>
				<button
					type="button"
					className="button primary"
					disabled={running}
					onClick={() => begin(() => api.start("run"))}
				>
					{running ? "도는 중…" : "끝까지 돌리기"}
				</button>
				{(error || message) && <p className="error">{error || message}</p>}
				{job && (
					<div className="log" aria-live="polite">
						{job.lines.slice(-12).map((line, i) => (
							// 줄은 늘기만 한다
							// biome-ignore lint/suspicious/noArrayIndexKey: 같은 글의 줄이 겹칠 수 있다
							<div key={i}>{line}</div>
						))}
						{job.code !== null && (
							<strong>{job.code === 0 ? "✓ 끝" : "! 볼 것이 있어요"}</strong>
						)}
					</div>
				)}
				<h2>폴더</h2>
				{where && (
					<div className="folders">
						<div>
							<span className="label">가져올 곳</span>
							<code>{where.raw}</code>
							<button
								type="button"
								className="button secondary"
								onClick={() => choose("raw")}
							>
								고르기
							</button>
						</div>
						<div>
							<span className="label">완성할 곳</span>
							<code>{where.done}</code>
							<button
								type="button"
								className="button secondary"
								onClick={() => choose("done")}
							>
								고르기
							</button>
						</div>
					</div>
				)}
			</section>
		</main>
	);
}
