import { ArrowRightIcon } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api, type Change } from "@/api";
import { Button } from "@/components/ui/button";
import { Kbd } from "@/components/ui/kbd";
import { Bar, useFail } from "@/parts";
import { useNewVersion } from "./NewVersion";

/** 설정: 버전과, 더 모으고 싶을 때 고친 말에 답하기. */
export function Settings() {
	return (
		<>
			<Bar title="설정" />
			<div className="min-h-0 flex-1 overflow-y-auto px-6 pb-6">
				<div className="mx-auto flex max-w-2xl flex-col gap-4 pt-2">
					<Version />
					<Teach />
				</div>
			</div>
		</>
	);
}

function Card({
	title,
	children,
}: {
	title: string;
	children: React.ReactNode;
}) {
	return (
		<section className="flex flex-col gap-3 rounded-2xl bg-card p-5 ring-1 ring-border">
			<h2 className="text-base font-semibold">{title}</h2>
			{children}
		</section>
	);
}

/** 지금 버전과 새 버전. 맥 앱 창에서만 안다. */
function Version() {
	const { found, inApp, said, busy, install } = useNewVersion();
	return (
		<Card title="버전">
			{inApp === false ? (
				<p className="text-muted-foreground">
					버전은 맥 앱 창에서 열었을 때만 알 수 있어요.
				</p>
			) : found ? (
				<div className="flex flex-wrap items-center gap-3">
					<p className="flex-1">
						지금 버전 <strong className="tabular-nums">{found.now}</strong>
						{found.new
							? ` · 새 버전 ${found.new}이 있어요`
							: " · 가장 새 버전이에요"}
					</p>
					{found.new && !said && (
						<Button size="sm" disabled={busy} onClick={install}>
							{busy ? "바꾸는 중" : "바꾸기"}
						</Button>
					)}
					{said && (
						<p role="status" className="w-full text-muted-foreground">
							{said}
						</p>
					)}
				</div>
			) : (
				<p className="text-muted-foreground">
					새 버전을 알아보지 못했어요. 인터넷에 연결되면 다시 알아봐요.
				</p>
			)}
		</Card>
	);
}

/** 고친 말에 하나씩 답해 다듬기를 잴 답을 모은다(`ptah label`과 같다). 가사는 바꾸지 않는다. */
function Teach() {
	const fail = useFail();
	const [todo, setTodo] = useState<Change[] | null>(null);
	const [count, setCount] = useState(0);
	useEffect(() => {
		api.toLabel().then(setTodo, fail);
	}, [fail]);
	const now = todo?.[0];
	const answer = useCallback(
		async (right: boolean | null) => {
			if (!now) return;
			try {
				if (right !== null) {
					await api.label({ before: now.before, after: now.after, right });
					setCount((n) => n + 1);
				}
				setTodo((t) => t?.slice(1) ?? null);
			} catch (e) {
				fail(e);
			}
		},
		[now, fail],
	);
	useEffect(() => {
		const key = (e: KeyboardEvent) => {
			if (
				e.target instanceof HTMLInputElement ||
				e.target instanceof HTMLTextAreaElement
			)
				return;
			if (e.key === "o") answer(true);
			else if (e.key === "x") answer(false);
			else if (e.key === "Enter") answer(null);
		};
		window.addEventListener("keydown", key);
		return () => window.removeEventListener("keydown", key);
	}, [answer]);

	return (
		<Card title="고친 말 가르치기">
			<p className="text-[13px] text-muted-foreground">
				답할수록 다듬기를 잘 재요. 급하지 않아요. 키보드 <Kbd>o</Kbd>는 맞아요,{" "}
				<Kbd>x</Kbd>는 틀려요, <Kbd>Enter</Kbd>는 건너뛰기. 여기 답은 가사를
				바꾸지 않아요.
			</p>
			{todo === null ? null : now ? (
				<>
					<div className="my-2 flex items-center justify-center gap-4 text-2xl font-semibold">
						<del className="font-normal text-muted-foreground decoration-2">
							<span className="sr-only">고치기 전 </span>
							{now.before}
						</del>
						<ArrowRightIcon
							aria-hidden="true"
							className="size-5 text-muted-foreground"
						/>
						<ins className="text-primary no-underline">
							<span className="sr-only">고친 뒤 </span>
							{now.after}
						</ins>
					</div>
					<p className="text-center">“{now.where}”</p>
					<p className="text-center text-[13px] text-muted-foreground">
						{now.songs}곡에서 고쳤어요
					</p>
					<div className="grid grid-cols-3 gap-2">
						<Button variant="secondary" onClick={() => answer(false)}>
							틀려요
						</Button>
						<Button variant="ghost" onClick={() => answer(null)}>
							건너뛰기
						</Button>
						<Button onClick={() => answer(true)}>맞아요</Button>
					</div>
				</>
			) : (
				<p>답할 말이 없어요.</p>
			)}
			{count > 0 && (
				<p className="text-[13px] text-muted-foreground">
					이번에 {count}개 답했어요
				</p>
			)}
		</Card>
	);
}
