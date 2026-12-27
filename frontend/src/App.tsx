import { useCallback, useEffect, useState } from "react";
import { api, type Detail, type Job, type Song, type Status } from "./api";
import { working } from "./lyrics";
import { AddSong } from "./screens/AddSong";
import { CloseAsk } from "./screens/CloseAsk";
import { NewVersion } from "./screens/NewVersion";
import { Review } from "./screens/Review";
import { Settings } from "./screens/Settings";
import { Empty, Library } from "./screens/Songs";
import { useJob } from "./useJob";

/** 화면을 만들 때 aind의 고정 커밋에서 받아 넣은 로고(brand.ts). 인터넷 없이도 뜬다. */
const LOGO = "/brand/ptah";

export type Screen =
	| { name: "library" }
	| { name: "add" }
	| { name: "edit"; song: Detail }
	| { name: "review" }
	| { name: "settings" };

/** 로고. 어두운 화면에서는 어두운 판을 쓴다(운영체제를 따른다). */
export function Logo({ size }: { size: number }) {
	return (
		<picture>
			<source
				srcSet={`${LOGO}-dark.svg`}
				media="(prefers-color-scheme: dark)"
			/>
			<img src={`${LOGO}-light.svg`} alt="" width={size} height={size} />
		</picture>
	);
}

/** 화면 다섯: 보관함, 노래 넣기(고치기), 확인 필요, 설정, 0곡일 때. */
export function App() {
	const [screen, setScreen] = useState<Screen>({ name: "library" });
	const [songs, setSongs] = useState<Song[] | null>(null);
	const [status, setStatus] = useState<Status | null>(null);
	const [q, setQ] = useState("");
	const [toast, setToast] = useState("");
	const [error, setError] = useState("");

	const load = useCallback(() => {
		api.songs().then(setSongs, (e: Error) => setError(e.message));
		api.status().then(setStatus, () => {});
	}, []);
	const finished = useCallback(
		(job: Job) => {
			load();
			if (job.problems.length) setError(failed(job));
			else setToast("다 됐어요");
		},
		[load],
	);
	const { job, running, watch } = useJob(finished);
	useEffect(load, [load]);
	useEffect(() => {
		if (!toast) return;
		const timer = setTimeout(() => setToast(""), 3200);
		return () => clearTimeout(timer);
	}, [toast]);

	const go = (next: Screen) => {
		setError("");
		setScreen(next);
		load();
	};
	const started = (command: string | null) => {
		if (command) watch();
	};
	const importFolder = async () => {
		try {
			started((await api.importFolder()).command);
		} catch (e) {
			setError(e instanceof Error ? e.message : String(e));
		}
	};

	const hasSongs = (songs?.length ?? 0) > 0;
	const library = screen.name === "library";
	return (
		<div className="page">
			<header className="top">
				<button
					type="button"
					className="brand"
					aria-label="보관함으로"
					onClick={() => go({ name: "library" })}
				>
					<Logo size={44} />
					<span>Ptah</span>
				</button>
				{library && hasSongs && (
					<label className="search">
						<svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24">
							<circle cx="11" cy="11" r="7" />
							<path d="M16.5 16.5 21 21" />
						</svg>
						<input
							type="search"
							aria-label="노래 찾기"
							placeholder="곡명, 가수, 앨범 찾기"
							value={q}
							onChange={(e) => setQ(e.target.value)}
						/>
					</label>
				)}
				<div className="top-actions">
					{running && job && (
						<span className="working" role="status">
							{working(job.stage, job.done, job.total)}
						</span>
					)}
					{(status?.review ?? 0) > 0 && screen.name !== "review" && (
						<button
							type="button"
							className="button notice"
							onClick={() => go({ name: "review" })}
						>
							확인 필요 {status?.review}
						</button>
					)}
					{hasSongs && library && (
						<button
							type="button"
							className="button primary"
							onClick={() => go({ name: "add" })}
						>
							노래 넣기
						</button>
					)}
					<button
						type="button"
						className="icon"
						aria-label="설정"
						onClick={() => go({ name: "settings" })}
					>
						<svg aria-hidden="true" width="24" height="24" viewBox="0 0 24 24">
							<circle cx="12" cy="12" r="3.2" />
							<path d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3M5.3 5.3l2.1 2.1M16.6 16.6l2.1 2.1M5.3 18.7l2.1-2.1M16.6 7.4l2.1-2.1" />
						</svg>
					</button>
				</div>
			</header>
			<NewVersion />
			{error && (
				<p className="error" role="alert">
					{error}
				</p>
			)}
			{library && songs !== null && !hasSongs && (
				<Empty onAdd={() => go({ name: "add" })} onImport={importFolder} />
			)}
			{library && hasSongs && songs && status && (
				<Library
					songs={songs}
					status={status}
					q={q}
					setQ={setQ}
					onEdit={(song) => go({ name: "edit", song })}
				/>
			)}
			{(screen.name === "add" || screen.name === "edit") && (
				<AddSong
					song={screen.name === "edit" ? screen.song : null}
					onDone={(said) => {
						setToast(said);
						go({ name: "library" });
					}}
					onCancel={() => go({ name: "library" })}
					onImport={importFolder}
				/>
			)}
			{screen.name === "review" && (
				<Review
					onEdit={(song) => go({ name: "edit", song })}
					onLeave={(command) => {
						started(command);
						go({ name: "library" });
					}}
				/>
			)}
			{screen.name === "settings" && <Settings />}
			{toast && (
				<div className="toast" role="status">
					{toast}
				</div>
			)}
			<CloseAsk />
		</div>
	);
}

/** 실패를 사람 말로. 무엇이 안 됐고 무엇을 하면 되는지. */
function failed(job: Job): string {
	const first = job.problems.slice(0, 3).join(" / ");
	const more =
		job.problems.length > 3 ? ` 외 ${job.problems.length - 3}개` : "";
	return `다 하지 못했어요. ${first}${more}. 고친 뒤 다시 돌리면 남은 것만 이어서 해요.`;
}
