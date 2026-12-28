import {
	CircleAlertIcon,
	CircleCheckIcon,
	SquareIcon,
	XIcon,
} from "lucide-react";
import { useState } from "react";
import type { Job } from "@/api";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";

/** 일 이름. 진행 막대의 이름으로 쓴다. */
const NAMES: Record<Job["command"], string> = {
	ingest: "노래 넣기",
	lyrics: "가사 다듬기",
	finish: "mp3 만들기",
	run: "가사 다듬기와 mp3 만들기",
	export: "꺼내기",
	words: "답한 말 반영하기",
};

/** 다 끝났을 때의 말. 시안처럼 한 줄에 드는 짧은 문장이다. */
const DONE: Record<Job["command"], string> = {
	ingest: "노래를 다 넣었어요",
	lyrics: "가사를 다 다듬었어요",
	finish: "mp3를 다 만들었어요",
	run: "가사와 mp3를 다 만들었어요",
	export: "다 꺼냈어요",
	words: "답한 말을 다 반영했어요",
};

/**
 * 왼쪽 아래 진행 상황. 가사 다듬기, 올리기, 꺼내기 모두 같은 자리와 모양이다.
 * 막대, 지금 곡, `3/8`, 멈추기. 끝나면 결과를 글로 보이고 닫기 단추를 둔다.
 */
export function Working({
	job,
	onStop,
	onClose,
}: {
	job: Job;
	onStop: () => Promise<void>;
	onClose: () => void;
}) {
	const [stopping, setStopping] = useState(false);
	const running = job.code === null;
	const name = NAMES[job.command];
	const head = running
		? stopping
			? "멈추는 중이에요"
			: job.stage || "준비하고 있어요"
		: job.over
			? "용량이 차서 멈췄어요"
			: job.code === 0
				? DONE[job.command]
				: "다 하지 못했어요";
	const value = job.total
		? (Math.min(job.done, job.total) / job.total) * 100
		: null;
	const count = job.total
		? `${Math.min(job.done, job.total)}/${job.total}`
		: "";
	const foot = running
		? job.current
		: job.code === 0
			? `${job.done}곡`
			: (job.problems[0] ?? "");
	return (
		<div
			className="flex flex-col gap-2.5 rounded-2xl bg-background p-3 ring-1 ring-border"
			role="status"
			aria-label={name}
		>
			<div className="flex items-center gap-2">
				{!running &&
					(job.code === 0 && !job.over ? (
						<CircleCheckIcon aria-hidden="true" className="size-4 shrink-0" />
					) : (
						<CircleAlertIcon
							aria-hidden="true"
							className="size-4 shrink-0 text-warn"
						/>
					))}
				<span className="flex-1 font-medium">{head}</span>
				{running ? (
					<Button
						variant="ghost"
						size="icon-xs"
						aria-label="멈추기"
						disabled={stopping}
						onClick={async () => {
							setStopping(true);
							try {
								await onStop();
							} catch {
								setStopping(false);
							}
						}}
					>
						<SquareIcon />
					</Button>
				) : (
					<Button
						variant="ghost"
						size="icon-xs"
						aria-label="닫기"
						onClick={onClose}
					>
						<XIcon />
					</Button>
				)}
			</div>
			<Progress value={running ? value : 100} aria-label={name} />
			<div className="flex justify-between gap-2 text-xs text-muted-foreground">
				<span className="truncate">{foot}</span>
				{count && <span className="tabular-nums">{count}</span>}
			</div>
		</div>
	);
}
