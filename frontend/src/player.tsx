// 재생. 완성본 mp3를 서버가 범위 요청 그대로 넘겨 준다(206). 디스크에 두지 않는다.
import {
	ListMusicIcon,
	PauseIcon,
	PlayIcon,
	Repeat1Icon,
	RepeatIcon,
	ShuffleIcon,
	SkipBackIcon,
	SkipForwardIcon,
	Volume2Icon,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, type Song } from "@/api";
import { Cover } from "@/common";
import { clock, remember, shuffle } from "@/order";
import { Button } from "@/ui/button";
import { Slider } from "@/ui/slider";

export type Loop = "off" | "all" | "one";

/** 재생 상태와 동작. App이 하나를 든다. */
export function usePlayer() {
	const audio = useRef<HTMLAudioElement | null>(null);
	const [now, setNow] = useState<Song | null>(null);
	const [on, setOn] = useState(false);
	const [at, setAt] = useState(0);
	const [queue, setQueue] = useState<Song[]>([]);
	const [base, setBase] = useState<Song[]>([]);
	const [mix, setMix] = useState(false);
	const [loop, setLoop] = useState<Loop>("off");
	const [vol, setVolState] = useState(70);
	const heard = useRef<Song[]>([]);
	const state = useRef({ now, queue, base, mix, loop, at });
	state.current = { now, queue, base, mix, loop, at };

	const el = useCallback(() => {
		if (!audio.current) {
			const a = new Audio();
			a.preload = "auto";
			a.volume = 0.7;
			a.addEventListener("play", () => setOn(true));
			a.addEventListener("pause", () => setOn(false));
			a.addEventListener("timeupdate", () => setAt(a.currentTime));
			audio.current = a;
		}
		return audio.current;
	}, []);

	const start = useCallback(
		(s: Song) => {
			heard.current = remember(heard.current, s);
			const a = el();
			a.src = api.play(s.id);
			setNow(s);
			setAt(0);
			void a.play().catch(() => setOn(false));
		},
		[el],
	);

	const toggle = useCallback(() => {
		const a = el();
		if (a.paused) void a.play().catch(() => setOn(false));
		else a.pause();
	}, [el]);

	const play = useCallback(
		(s: Song, list?: Song[]) => {
			const { now, mix } = state.current;
			if (now?.id === s.id) return toggle();
			if (list) {
				setBase(list);
				setQueue(
					mix
						? [
								s,
								...shuffle(
									list.filter((x) => x.id !== s.id),
									heard.current,
									s,
								),
							]
						: list,
				);
			}
			start(s);
		},
		[start, toggle],
	);

	const playAll = useCallback(
		(list: Song[], mixed: boolean) => {
			if (!list.length) return;
			const q = mixed ? shuffle(list, heard.current) : list;
			setMix(mixed);
			setBase(list);
			setQueue(q);
			start(q[0]);
		},
		[start],
	);

	const toggleMix = useCallback(() => {
		const { now, base, mix } = state.current;
		const rest = base.filter((x) => x.id !== now?.id);
		if (now) setQueue(mix ? base : [now, ...shuffle(rest, heard.current, now)]);
		setMix(!mix);
	}, []);

	const seek = useCallback(
		(t: number) => {
			el().currentTime = t;
			setAt(t);
		},
		[el],
	);

	const skip = useCallback(
		(d: number, ended = false) => {
			const { now, queue, base, mix, loop, at } = state.current;
			if (!now) return;
			const a = el();
			if (ended && loop === "one") {
				a.currentTime = 0;
				void a.play();
				return;
			}
			if (d < 0 && at > 3) return seek(0);
			const i = queue.findIndex((x) => x.id === now.id) + d;
			if (queue[i]) start(queue[i]);
			else if (d > 0 && loop === "all") {
				const q = mix ? shuffle(base, heard.current, now) : base;
				setQueue(q);
				start(q[0]);
			} else if (d > 0) {
				a.pause();
				seek(0);
			}
		},
		[el, seek, start],
	);

	useEffect(() => {
		const a = el();
		const ended = () => skip(1, true);
		a.addEventListener("ended", ended);
		return () => a.removeEventListener("ended", ended);
	}, [el, skip]);

	// 스페이스로 일시정지와 계속
	useEffect(() => {
		const f = (e: KeyboardEvent) => {
			if (
				e.code === "Space" &&
				state.current.now &&
				!(e.target as HTMLElement).closest(
					"input,textarea,button,select,[role=slider]",
				)
			) {
				e.preventDefault();
				toggle();
			}
		};
		addEventListener("keydown", f);
		return () => removeEventListener("keydown", f);
	}, [toggle]);

	/** 다음에 재생. */
	const next = useCallback(
		(s: Song) => {
			const { now } = state.current;
			if (!now) return start(s);
			setQueue((q) => {
				const l = q.filter((x) => x.id !== s.id || x.id === now.id);
				const i = l.findIndex((x) => x.id === now.id);
				return [...l.slice(0, i + 1), s, ...l.slice(i + 1)];
			});
		},
		[start],
	);

	/** 지운 곡을 줄에서 뺀다. 지금 곡이면 멈춘다. */
	const forget = useCallback(
		(ids: Set<number>) => {
			setQueue((q) => q.filter((x) => !ids.has(x.id)));
			setBase((q) => q.filter((x) => !ids.has(x.id)));
			heard.current = heard.current.filter((x) => !ids.has(x.id));
			if (state.current.now && ids.has(state.current.now.id)) {
				el().pause();
				el().removeAttribute("src");
				setNow(null);
			}
		},
		[el],
	);

	/** 곡 정보가 바뀌면 지금 곡과 줄의 정보도 바꾼다. */
	const refresh = useCallback((songs: Song[]) => {
		const by = new Map(songs.map((s) => [s.id, s]));
		const swap = (l: Song[]) => l.map((s) => by.get(s.id) ?? s);
		setQueue(swap);
		setBase(swap);
		setNow((n) => (n ? (by.get(n.id) ?? n) : n));
	}, []);

	const setVol = useCallback(
		(v: number) => {
			el().volume = v / 100;
			setVolState(v);
		},
		[el],
	);

	return {
		now,
		on,
		at,
		queue,
		mix,
		loop,
		vol,
		play,
		playAll,
		toggle,
		toggleMix,
		skip,
		seek,
		setLoop,
		setVol,
		next,
		forget,
		refresh,
	};
}

export type PlayerState = ReturnType<typeof usePlayer>;

/** 아래 재생 막대. */
export function Player({ p }: { p: PlayerState }) {
	const [show, setShow] = useState(false);
	const { now } = p;
	if (!now) return null;
	const coming = p.queue.slice(p.queue.findIndex((x) => x.id === now.id) + 1);
	const num = (v: number | readonly number[]) =>
		Array.isArray(v) ? (v as number[])[0] : (v as number);
	const lit = (b: boolean) => (b ? "text-primary" : "text-muted-foreground");
	const names = { off: "반복 안 함", all: "전체 반복", one: "한 곡 반복" };
	return (
		<section
			aria-label="재생"
			className="bg-background relative grid h-20 shrink-0 grid-cols-[1fr_minmax(260px,1.6fr)_1fr] items-center gap-4 border-t px-5"
		>
			<div className="flex min-w-0 items-center gap-3">
				<Cover src={now.art} className="size-12 rounded-lg" />
				<div className="min-w-0">
					<div className="truncate font-medium">{now.title}</div>
					<div className="text-muted-foreground truncate text-[13px]">
						{now.artist}
					</div>
				</div>
			</div>
			<div className="flex flex-col items-center gap-1">
				<div className="flex items-center gap-1">
					<Button
						variant="ghost"
						size="icon-sm"
						aria-label="셔플"
						aria-pressed={p.mix}
						title="셔플"
						className={lit(p.mix)}
						onClick={p.toggleMix}
					>
						<ShuffleIcon />
					</Button>
					<Button
						variant="ghost"
						size="icon-sm"
						aria-label="이전 곡"
						onClick={() => p.skip(-1)}
					>
						<SkipBackIcon className="fill-current" />
					</Button>
					<Button
						size="icon"
						aria-label={p.on ? "일시정지" : "재생"}
						onClick={p.toggle}
					>
						{p.on ? (
							<PauseIcon className="fill-current" />
						) : (
							<PlayIcon className="fill-current" />
						)}
					</Button>
					<Button
						variant="ghost"
						size="icon-sm"
						aria-label="다음 곡"
						onClick={() => p.skip(1)}
					>
						<SkipForwardIcon className="fill-current" />
					</Button>
					<Button
						variant="ghost"
						size="icon-sm"
						aria-label={names[p.loop]}
						title={names[p.loop]}
						className={lit(p.loop !== "off")}
						onClick={() =>
							p.setLoop(
								({ off: "all", all: "one", one: "off" } as const)[p.loop],
							)
						}
					>
						{p.loop === "one" ? <Repeat1Icon /> : <RepeatIcon />}
					</Button>
				</div>
				<div className="text-muted-foreground flex w-full items-center gap-2.5 text-xs tabular-nums">
					<span className="w-8 text-right">{clock(p.at)}</span>
					<Slider
						aria-label="재생 위치"
						value={[p.at]}
						max={now.seconds}
						onValueChange={(v) => p.seek(num(v))}
					/>
					<span className="w-8">{clock(now.seconds)}</span>
				</div>
			</div>
			<div className="flex items-center justify-end gap-2">
				<Button
					variant="ghost"
					size="icon-sm"
					aria-label="다음 곡 목록"
					aria-expanded={show}
					title="다음 곡 목록"
					className={lit(show)}
					onClick={() => setShow(!show)}
				>
					<ListMusicIcon />
				</Button>
				<div className="flex w-28 items-center gap-2 max-lg:hidden">
					<Volume2Icon className="text-muted-foreground size-4 shrink-0" />
					<Slider
						aria-label="음량"
						value={[p.vol]}
						onValueChange={(v) => p.setVol(num(v))}
					/>
				</div>
			</div>
			{show && (
				<section
					aria-label="다음 곡 목록"
					className="bg-popover ring-border absolute right-4 bottom-[88px] z-30 flex max-h-96 w-80 flex-col rounded-2xl shadow-2xl ring-1"
				>
					<h2 className="px-4 pt-3.5 pb-2 font-semibold">
						다음 곡{" "}
						<span className="text-muted-foreground font-normal">
							{coming.length}
						</span>
					</h2>
					<ol className="overflow-y-auto px-2 pb-2">
						{coming.slice(0, 50).map((s) => (
							<li key={s.id}>
								<button
									type="button"
									onClick={() => p.play(s)}
									className="hover:bg-muted focus-visible:ring-ring flex w-full items-center gap-3 rounded-lg px-2 py-1.5 text-left outline-none focus-visible:ring-2"
								>
									<Cover src={s.art} className="size-8 rounded-md" />
									<span className="min-w-0 flex-1">
										<span className="block truncate font-medium">
											{s.title}
										</span>
										<span className="text-muted-foreground block truncate text-xs">
											{s.artist}
										</span>
									</span>
								</button>
							</li>
						))}
					</ol>
					{!coming.length && (
						<p className="text-muted-foreground px-4 pb-4">남은 곡이 없어요</p>
					)}
				</section>
			)}
		</section>
	);
}
