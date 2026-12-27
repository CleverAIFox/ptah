import { useEffect, useMemo, useState } from "react";
import { Logo } from "../App";
import { api, type Detail, type Song, type Status } from "../api";
import { bare, clock, hours, topArtists } from "../lyrics";

/** 보관함. 위에 수와 많이 담은 가수, 아래에 노래. 누르면 오른쪽에 크게 본다. */
export function Library({
	songs,
	status,
	q,
	setQ,
	onEdit,
}: {
	songs: Song[];
	status: Status;
	q: string;
	setQ: (q: string) => void;
	onEdit: (song: Detail) => void;
}) {
	const [desc, setDesc] = useState(false);
	const [pick, setPick] = useState<number | null>(null);
	const want = bare(q);
	const found = useMemo(() => {
		const hit = songs.filter(
			(s) =>
				!want ||
				[s.title, s.artist, s.album].some((t) => bare(t).includes(want)),
		);
		return hit.sort(
			(a, b) => a.title.localeCompare(b.title, "ko") * (desc ? -1 : 1),
		);
	}, [songs, want, desc]);
	const top = useMemo(
		() =>
			topArtists(
				songs.map((s) => s.artist),
				pick === null ? 5 : 3,
			),
		[songs, pick],
	);

	return (
		<main className="library">
			<div className="library-main">
				<section aria-label="한눈에 보기" className="glance">
					<div>
						<h1 className="big">{status.songs}곡</h1>
						<p className="muted">
							앨범 {status.albums}장 · 가수 {status.artists}명 ·{" "}
							{hours(status.seconds)}
						</p>
					</div>
					<div className="top-artists">
						<span className="label">많이 담은 가수</span>
						<div className="bar">
							{top.map(([name, n], i) => (
								<button
									key={name}
									type="button"
									className={i < 2 ? "bar-item strong" : "bar-item"}
									style={{ flexGrow: n }}
									aria-pressed={q === name}
									onClick={() => {
										setQ(q === name ? "" : name);
										setPick(null);
									}}
								>
									<span>{name}</span>
									<strong>{n}</strong>
								</button>
							))}
						</div>
					</div>
				</section>
				<section className="card list">
					<div className="list-head">
						<span className="strong">
							{want ? `찾은 노래 ${found.length}` : "모든 노래"}
						</span>
						<button
							type="button"
							className="link"
							onClick={() => setDesc(!desc)}
						>
							{desc ? "가나다 거꾸로 ↑" : "가나다순 ↓"}
						</button>
					</div>
					{found.length === 0 ? (
						<div className="nothing">
							<p className="nothing-title">‘{q}’ 노래는 없어요</p>
							<p className="muted">다른 말로 찾아보거나 새로 넣어 보세요.</p>
						</div>
					) : (
						<table className="songs">
							<thead>
								<tr>
									<th scope="col">곡</th>
									<th scope="col" className="col-album">
										앨범
									</th>
									<th scope="col" className="col-length">
										길이
									</th>
								</tr>
							</thead>
							<tbody>
								{found.map((s) => (
									<tr
										key={s.id}
										className={s.id === pick ? "picked" : undefined}
									>
										<th scope="row">
											<button
												type="button"
												className="row-open"
												aria-expanded={s.id === pick}
												onClick={() => setPick(s.id === pick ? null : s.id)}
											>
												<img
													className="cover"
													src={s.art}
													alt=""
													loading="lazy"
													decoding="async"
													width={52}
													height={52}
												/>
												<span className="row-text">
													<span className="row-title">{s.title}</span>
													<span className="muted ellipsis">{s.artist}</span>
												</span>
											</button>
										</th>
										<td className="col-album muted">
											<div className="ellipsis">{s.album}</div>
										</td>
										<td className="col-length muted">{clock(s.seconds)}</td>
									</tr>
								))}
							</tbody>
						</table>
					)}
				</section>
			</div>
			{pick !== null && (
				<SongPanel id={pick} onClose={() => setPick(null)} onEdit={onEdit} />
			)}
		</main>
	);
}

function SongPanel({
	id,
	onClose,
	onEdit,
}: {
	id: number;
	onClose: () => void;
	onEdit: (song: Detail) => void;
}) {
	const [song, setSong] = useState<Detail | null>(null);
	const [error, setError] = useState("");
	useEffect(() => {
		setSong(null);
		api.song(id).then(setSong, (e: Error) => setError(e.message));
	}, [id]);
	if (error) return <aside className="card panel error">{error}</aside>;
	if (!song) return <aside className="card panel muted">불러오고 있어요</aside>;
	return (
		<aside aria-label="고른 노래" className="card panel">
			<img className="cover-big" src={song.art} alt="앨범아트" />
			<div>
				<h2 className="panel-title">{song.title}</h2>
				<p className="panel-artist">{song.artist}</p>
				<p className="muted">
					{song.album} · {clock(song.seconds)}
				</p>
			</div>
			<div className="pair-buttons">
				<button
					type="button"
					className="button secondary"
					onClick={() => onEdit(song)}
				>
					고치기
				</button>
				<button type="button" className="button secondary" onClick={onClose}>
					닫기
				</button>
			</div>
			<div className="lyrics">{song.lyrics || "가사가 없는 곡이에요."}</div>
		</aside>
	);
}

/** 0곡일 때. */
export function Empty({
	onAdd,
	onImport,
}: {
	onAdd: () => void;
	onImport: () => void;
}) {
	return (
		<main className="empty">
			<Logo size={168} />
			<h1 className="empty-title">첫 노래를 넣어 볼까요?</h1>
			<p className="muted lead">
				넣은 노래는 가사까지 다듬어서 여기에 모아 둬요.
			</p>
			<div className="pair-buttons center">
				<button type="button" className="button primary large" onClick={onAdd}>
					노래 넣기
				</button>
				<button
					type="button"
					className="button secondary large"
					onClick={onImport}
				>
					폴더째 가져오기
				</button>
			</div>
		</main>
	);
}
