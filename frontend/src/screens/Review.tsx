import { useEffect, useRef, useState } from "react";
import { Logo } from "../App";
import { api, type Detail, type Song, type Word } from "../api";
import { clock } from "../lyrics";
import { Outbox } from "../outbox";

type Item = { kind: "song"; song: Song } | { kind: "word"; word: Word };

/** 확인 필요. 한 번에 하나씩 묻는다. 고친 말의 답은 모아 두었다가 나갈 때 한 번만 보낸다. */
export function Review({
	onEdit,
	onLeave,
}: {
	onEdit: (song: Detail) => void;
	onLeave: (command: string | null) => void;
}) {
	const [items, setItems] = useState<Item[] | null>(null);
	const [at, setAt] = useState(0);
	const [error, setError] = useState("");
	const box = useRef(new Outbox());

	useEffect(() => {
		api.review().then(
			(r) =>
				setItems([
					...r.songs.map((song): Item => ({ kind: "song", song })),
					...r.words.map((word): Item => ({ kind: "word", word })),
				]),
			(e: Error) => setError(e.message),
		);
	}, []);

	// 모은 답을 보낸다. 서버가 받은 것만 지우고, 도장을 찍은 곡이 있으면 가사부터 mp3까지 한 번 돌린다
	const flush = () =>
		box.current.send(
			async (answers) => (await api.answer(answers)).command,
			async () => (await api.start("finish")).command,
		);
	const leave = async () => {
		try {
			onLeave(await flush());
		} catch (e) {
			setError(
				`답을 아직 보내지 못했어요. ${e instanceof Error ? e.message : String(e)} 조금 뒤에 다시 눌러 주세요.`,
			);
		}
	};
	const flushRef = useRef(flush);
	flushRef.current = flush;
	// 다른 화면으로 나가도 모은 답을 보내 본다. 실패하면 서버에 적히지 않아 다음에 다시 묻는다
	useEffect(
		() => () => {
			flushRef.current().catch(() => {});
		},
		[],
	);

	if (error && items === null)
		return <main className="review error">{error}</main>;
	if (items === null)
		return <main className="review muted">불러오고 있어요</main>;
	const now = items[at];
	const left = items.length - at;
	const next = () => setAt(at + 1);

	if (!now) {
		return (
			<main className="review done">
				<Logo size={128} />
				<h1>다 봤어요</h1>
				<button type="button" className="button primary large" onClick={leave}>
					보관함으로
				</button>
			</main>
		);
	}
	return (
		<main className="review">
			{error && (
				<p className="error" role="alert">
					{error}
				</p>
			)}
			<div className="card ask">
				{now.kind === "song" ? (
					<>
						<div>
							<p className="muted">{left}개 남았어요</p>
							<h1>옮겨 적은 게 맞나요?</h1>
						</div>
						<img className="cover-ask" src={now.song.art} alt="앨범아트" />
						<dl className="facts">
							<dt>곡명</dt>
							<dd>{now.song.title}</dd>
							<dt>가수</dt>
							<dd>{now.song.artist}</dd>
							<dt>앨범</dt>
							<dd>{now.song.album}</dd>
							<dt>길이</dt>
							<dd>{clock(now.song.seconds)}</dd>
						</dl>
						<div className="pair-buttons">
							<button
								type="button"
								className="button secondary large"
								onClick={async () => {
									// 모은 답은 이 화면을 떠날 때 보낸다
									try {
										onEdit(await api.song(now.song.id));
									} catch (e) {
										setError(e instanceof Error ? e.message : String(e));
									}
								}}
							>
								고치기
							</button>
							<button
								type="button"
								className="button primary large"
								onClick={async () => {
									try {
										await api.verify([now.song.id]);
										box.current.stamp();
										next();
									} catch (e) {
										setError(e instanceof Error ? e.message : String(e));
									}
								}}
							>
								맞아요
							</button>
						</div>
					</>
				) : (
					<>
						<div>
							<p className="muted">{left}개 남았어요</p>
							<h1>이렇게 고친 게 맞나요?</h1>
						</div>
						<div className="change">
							<span className="was">{now.word.before}</span>
							<svg
								role="img"
								aria-label="다음으로 고침"
								width="32"
								height="32"
								viewBox="0 0 24 24"
							>
								<path d="M4 12h15M13 6l6 6-6 6" />
							</svg>
							<strong className="now">{now.word.after}</strong>
						</div>
						<p className="in-line">
							“{now.word.line}”
							<br />
							<span className="muted">{now.word.where}</span>
						</p>
						<div className="pair-buttons">
							<button
								type="button"
								className="button secondary large"
								onClick={() => {
									box.current.add({ ...now.word, right: false });
									next();
								}}
							>
								원래대로
							</button>
							<button
								type="button"
								className="button primary large"
								onClick={() => {
									box.current.add({ ...now.word, right: true });
									next();
								}}
							>
								맞아요
							</button>
						</div>
					</>
				)}
			</div>
			<button type="button" className="link" onClick={leave}>
				나중에 할게요
			</button>
		</main>
	);
}
