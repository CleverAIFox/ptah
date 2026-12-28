import { ArrowRightIcon, CheckIcon } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, type Detail, Offline, type Song, type Word } from "@/api";
import { Button } from "@/components/ui/button";
import {
	Empty,
	EmptyContent,
	EmptyHeader,
	EmptyMedia,
	EmptyTitle,
} from "@/components/ui/empty";
import { Kbd } from "@/components/ui/kbd";
import { Spinner } from "@/components/ui/spinner";
import { clock } from "@/lyrics";
import { Outbox } from "@/outbox";
import { Bar, Cover, said, useFail } from "@/parts";
import { EditSong } from "./EditSong";

type Item = { kind: "song"; song: Song } | { kind: "word"; word: Word };

/**
 * 확인 필요. 한 번에 하나씩 묻는다. 옮겨 적은 곡은 도장을 찍고, 고친 말은 ←(원래대로)와 →(맞아요)로 답한다.
 * 답은 모아 두었다가 나갈 때 한 번만 보낸다.
 */
export function Review({
	onLeave,
	onChanged,
}: {
	onLeave: (command: string | null) => void;
	onChanged: (said: string) => void;
}) {
	const fail = useFail();
	const [items, setItems] = useState<Item[] | null>(null);
	const [at, setAt] = useState(0);
	const [error, setError] = useState("");
	const [editing, setEditing] = useState<Detail | null>(null);
	const box = useRef(new Outbox());

	useEffect(() => {
		api
			.review()
			.then(
				(r) =>
					setItems([
						...r.songs.map((song): Item => ({ kind: "song", song })),
						...r.words.map((word): Item => ({ kind: "word", word })),
					]),
				fail,
			);
	}, [fail]);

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
			if (e instanceof Offline) fail(e);
			else
				setError(
					`답을 아직 보내지 못했어요. ${said(e)} 조금 뒤에 다시 눌러 주세요.`,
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

	const now = items?.[at];
	const left = items ? items.length - at : 0;
	const next = useCallback(() => setAt((n) => n + 1), []);
	const answer = useCallback(
		(right: boolean) => {
			if (now?.kind !== "word") return;
			box.current.add({ ...now.word, right });
			next();
		},
		[now, next],
	);
	useEffect(() => {
		const key = (e: KeyboardEvent) => {
			if (editing) return;
			if (e.key === "ArrowLeft") answer(false);
			else if (e.key === "ArrowRight") answer(true);
		};
		window.addEventListener("keydown", key);
		return () => window.removeEventListener("keydown", key);
	}, [answer, editing]);

	const stamp = async (song: Song) => {
		try {
			await api.verify([song.id]);
			box.current.stamp();
			next();
		} catch (e) {
			if (e instanceof Offline) fail(e);
			else setError(said(e));
		}
	};
	const edit = async (song: Song) => {
		try {
			setEditing(await api.song(song.id));
		} catch (e) {
			fail(e);
		}
	};

	return (
		<>
			<Bar title="확인 필요" sub={left ? `${left}개 남음` : undefined}>
				<Button variant="ghost" onClick={leave}>
					나중에
				</Button>
			</Bar>
			<div className="flex min-h-0 flex-1 flex-col items-center justify-center overflow-y-auto px-6 pb-24">
				{error && (
					<p role="alert" className="mb-6 font-medium text-destructive">
						{error}
					</p>
				)}
				{items === null ? (
					<Spinner aria-label="불러오고 있어요" />
				) : now?.kind === "word" ? (
					<div className="flex w-full max-w-md flex-col items-center text-center">
						<p className="text-muted-foreground">이렇게 고친 게 맞나요?</p>
						<div className="my-7 flex items-center gap-5 text-4xl font-semibold">
							<del className="font-normal text-muted-foreground line-through decoration-2">
								<span className="sr-only">고치기 전 </span>
								{now.word.before}
							</del>
							<ArrowRightIcon
								aria-hidden="true"
								className="size-6 text-muted-foreground"
							/>
							<ins className="text-primary no-underline">
								<span className="sr-only">고친 뒤 </span>
								{now.word.after}
							</ins>
						</div>
						<p className="text-base">“{now.word.line}”</p>
						{now.word.where && (
							<p className="mt-1 text-[13px] text-muted-foreground">
								{now.word.where}
							</p>
						)}
						<div className="mt-9 grid w-full grid-cols-2 gap-3">
							<Button
								variant="secondary"
								size="lg"
								onClick={() => answer(false)}
							>
								원래대로 <Kbd>←</Kbd>
							</Button>
							<Button size="lg" onClick={() => answer(true)}>
								맞아요{" "}
								<Kbd className="bg-transparent text-inherit ring-1 ring-current/40">
									→
								</Kbd>
							</Button>
						</div>
					</div>
				) : now?.kind === "song" ? (
					<div className="flex w-full max-w-md flex-col items-center text-center">
						<p className="text-muted-foreground">옮겨 적은 게 맞나요?</p>
						<Cover
							src={now.song.art}
							className="my-6 aspect-square w-40 rounded-2xl shadow-xl"
						/>
						<dl className="grid w-full grid-cols-[auto_1fr] gap-x-6 gap-y-2 text-left text-base">
							<dt className="text-muted-foreground">곡명</dt>
							<dd className="font-medium">{now.song.title}</dd>
							<dt className="text-muted-foreground">가수</dt>
							<dd>{now.song.artist}</dd>
							<dt className="text-muted-foreground">앨범</dt>
							<dd>{now.song.album}</dd>
							<dt className="text-muted-foreground">길이</dt>
							<dd className="tabular-nums">{clock(now.song.seconds)}</dd>
						</dl>
						<div className="mt-9 grid w-full grid-cols-2 gap-3">
							<Button
								variant="secondary"
								size="lg"
								onClick={() => edit(now.song)}
							>
								고치기
							</Button>
							<Button size="lg" onClick={() => stamp(now.song)}>
								맞아요
							</Button>
						</div>
					</div>
				) : (
					<Empty className="border-0">
						<EmptyHeader>
							<EmptyMedia variant="icon">
								<CheckIcon />
							</EmptyMedia>
							<EmptyTitle>다 봤어요</EmptyTitle>
						</EmptyHeader>
						<EmptyContent>
							<Button onClick={leave}>보관함으로</Button>
						</EmptyContent>
					</Empty>
				)}
			</div>
			<EditSong
				song={editing}
				onClose={() => setEditing(null)}
				onSaved={(did) => {
					const id = editing?.id;
					setEditing(null);
					onChanged(did || "고쳤어요");
					// 고친 값으로 다시 묻는다
					if (id !== undefined)
						api
							.song(id)
							.then(
								(song) =>
									setItems(
										(list) =>
											list?.map((it) =>
												it.kind === "song" && it.song.id === id
													? { kind: "song", song }
													: it,
											) ?? null,
									),
								fail,
							);
				}}
			/>
		</>
	);
}
