// 확인 필요: 가사 교정에서 판정자가 모른다고 한 고침을 하나씩 묻는다. 시안의 Review와 같다.
import { ArrowRightIcon, CheckIcon } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api, Problem, type Word } from "@/api";
import { Bar } from "@/common";
import { Button } from "@/ui/button";
import {
	Empty,
	EmptyContent,
	EmptyHeader,
	EmptyMedia,
	EmptyTitle,
} from "@/ui/empty";
import { Kbd } from "@/ui/kbd";

export function Review({
	back,
	changed,
	say,
}: {
	back: () => void;
	changed: () => void;
	say: (text: string) => void;
}) {
	const [words, setWords] = useState<Word[] | null>(null);
	const [busy, setBusy] = useState(false);
	const load = useCallback(() => {
		api
			.review()
			.then(setWords)
			.catch(() => setWords([]));
	}, []);
	useEffect(load, [load]);
	const w = words?.[0];
	const answer = useCallback(
		async (right: boolean) => {
			if (!w || busy) return;
			setBusy(true);
			try {
				await api.answer(w, right);
				setWords((l) => (l ? l.slice(1) : l));
				changed();
			} catch (e) {
				say(e instanceof Problem ? e.message : "답을 적지 못했어요");
			} finally {
				setBusy(false);
			}
		},
		[w, busy, changed, say],
	);
	useEffect(() => {
		const f = (e: KeyboardEvent) => {
			if (e.key === "ArrowLeft") void answer(false);
			if (e.key === "ArrowRight") void answer(true);
		};
		addEventListener("keydown", f);
		return () => removeEventListener("keydown", f);
	}, [answer]);
	const left = words?.length ?? 0;
	return (
		<>
			<Bar title="확인 필요" sub={left ? `${left}개 남음` : undefined}>
				<Button variant="ghost" onClick={back}>
					나중에
				</Button>
			</Bar>
			<div className="flex min-h-0 flex-1 flex-col items-center justify-center px-6 pb-24">
				{words === null ? null : w ? (
					<div className="flex w-full max-w-md flex-col items-center text-center">
						<p className="text-muted-foreground">이렇게 고친 게 맞나요?</p>
						<div className="my-7 flex items-center gap-5 text-4xl font-semibold">
							<span className="text-muted-foreground/70 font-normal line-through decoration-2">
								{w.before}
							</span>
							<ArrowRightIcon className="text-muted-foreground size-6" />
							<span className="text-primary">{w.after}</span>
						</div>
						<p className="text-base">“{w.text}”</p>
						<p className="text-muted-foreground mt-1 text-[13px]">{w.where}</p>
						<div className="mt-9 grid w-full grid-cols-2 gap-3">
							<Button
								variant="secondary"
								size="lg"
								disabled={busy}
								onClick={() => answer(false)}
							>
								원래대로 <Kbd>←</Kbd>
							</Button>
							<Button size="lg" disabled={busy} onClick={() => answer(true)}>
								맞아요 <Kbd className="bg-white/20 text-inherit">→</Kbd>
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
							<Button onClick={back}>보관함으로</Button>
						</EmptyContent>
					</Empty>
				)}
			</div>
		</>
	);
}
