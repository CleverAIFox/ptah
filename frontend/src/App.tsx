import { CircleAlertIcon, XIcon } from "lucide-react";
import { type CSSProperties, useCallback, useEffect, useState } from "react";
import {
	api,
	type Job,
	Offline as OfflineError,
	type Song,
	type Status,
} from "@/api";
import {
	AlertDialog,
	AlertDialogCancel,
	AlertDialogContent,
	AlertDialogDescription,
	AlertDialogFooter,
	AlertDialogHeader,
	AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { SidebarInset, SidebarProvider } from "@/components/ui/sidebar";
import { Spinner } from "@/components/ui/spinner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { gb } from "@/lyrics";
import { Fail, said } from "@/parts";
import { Add } from "@/screens/AddSong";
import { CloseAsk } from "@/screens/CloseAsk";
import { NewVersion } from "@/screens/NewVersion";
import { Offline } from "@/screens/Offline";
import { Review } from "@/screens/Review";
import { Settings } from "@/screens/Settings";
import { Side, type View } from "@/screens/Side";
import { Library } from "@/screens/Songs";
import { useJob } from "@/useJob";

/** 넘겨도 돼요를 고르면 다시 시작할 수 있는 일. */
const RESTART = ["ingest", "run", "finish", "lyrics"] as const;
type Restart = (typeof RESTART)[number];
const canRestart = (c: Job["command"]): c is Restart =>
	(RESTART as readonly string[]).includes(c);

/** 화면: 왼쪽 메뉴, 가운데 보관함·노래 넣기·확인 필요·설정. 첫 화면은 보관함이다(ADR-0012). */
export function App() {
	const [view, setView] = useState<View>("library");
	const [q, setQ] = useState("");
	const [songs, setSongs] = useState<Song[] | null>(null);
	const [status, setStatus] = useState<Status | null>(null);
	const [offline, setOffline] = useState(false);
	const [error, setError] = useState("");
	const [toast, setToast] = useState("");
	const [over, setOver] = useState<Job | null>(null);
	/** 다시 해 보기를 누를 때마다 는다. 화면을 새로 그려 다시 읽게 한다 */
	const [tries, setTries] = useState(0);

	const fail = useCallback((e: unknown) => {
		if (e instanceof OfflineError) setOffline(true);
		else setError(said(e));
	}, []);
	const load = useCallback(() => {
		api.songs().then(setSongs, fail);
		api.status().then(setStatus, fail);
	}, [fail]);
	const finished = useCallback(
		(job: Job) => {
			load();
			if (job.over) setOver(job);
			else if (job.code === 0) setToast("다 됐어요");
			else if (job.problems.length) setError(failed(job));
		},
		[load],
	);
	const { job, watch, close } = useJob(finished);
	useEffect(load, [load]);
	useEffect(() => {
		if (!toast) return;
		const timer = setTimeout(() => setToast(""), 3200);
		return () => clearTimeout(timer);
	}, [toast]);

	const go = (next: View, query = "") => {
		setError("");
		setView(next);
		setQ(query);
		load();
	};
	const started = (command: string | null) => {
		if (command) watch();
	};
	const retry = () => {
		setOffline(false);
		setError("");
		setTries((n) => n + 1);
		load();
	};
	const restart = async () => {
		const was = over;
		setOver(null);
		if (!was || !canRestart(was.command)) return;
		try {
			started((await api.start(was.command, true)).command);
		} catch (e) {
			fail(e);
		}
	};

	return (
		<Fail.Provider value={fail}>
			<TooltipProvider>
				<SidebarProvider
					style={{ "--sidebar-width": "15rem" } as CSSProperties}
					className="h-svh min-h-0"
				>
					<Side
						view={view}
						q={q}
						go={go}
						songs={offline ? null : songs}
						status={offline ? null : status}
						job={job}
						onStop={async () => {
							await api.stop();
						}}
						onClose={close}
					/>
					<SidebarInset className="min-h-0 min-w-0 overflow-hidden">
						{offline ? (
							<Offline onRetry={retry} />
						) : (
							<Main key={tries}>
								<NewVersion />
								{error && (
									<div className="px-6 pt-3">
										<div
											role="alert"
											className="flex items-start gap-2.5 rounded-2xl border px-4 py-3 text-destructive"
										>
											<CircleAlertIcon
												aria-hidden="true"
												className="mt-0.5 size-4 shrink-0"
											/>
											<p className="flex-1">{error}</p>
											<Button
												variant="ghost"
												size="icon-xs"
												aria-label="알림 닫기"
												onClick={() => setError("")}
											>
												<XIcon />
											</Button>
										</div>
									</div>
								)}
								{view === "library" &&
									(songs === null ? (
										<div className="flex flex-1 items-center justify-center">
											{!error && <Spinner aria-label="불러오고 있어요" />}
										</div>
									) : (
										<Library
											songs={songs}
											status={status}
											q={q}
											setQ={setQ}
											onAdd={() => go("add")}
											onChanged={(text) => {
												setToast(text);
												load();
											}}
											onStarted={started}
										/>
									))}
								{view === "add" && (
									<Add
										onStarted={(command) => {
											started(command);
											go("library");
										}}
										onBack={() => go("library")}
									/>
								)}
								{view === "review" && (
									<Review
										onLeave={(command) => {
											started(command);
											go("library");
										}}
										onChanged={(text) => {
											setToast(text);
											load();
										}}
									/>
								)}
								{view === "settings" && <Settings />}
							</Main>
						)}
					</SidebarInset>
				</SidebarProvider>
				{toast && (
					<div
						role="status"
						className="fixed bottom-6 left-1/2 z-50 -translate-x-1/2 rounded-full bg-foreground px-4 py-2 text-background shadow-lg"
					>
						{toast}
					</div>
				)}
				<AlertDialog
					open={over !== null}
					onOpenChange={(o) => !o && setOver(null)}
				>
					<AlertDialogContent>
						<AlertDialogHeader>
							<AlertDialogTitle>
								용량이 {gb(status?.usage.block ?? 9.8e9)}를 넘어요. 넘겨도 돼요?
							</AlertDialogTitle>
							<AlertDialogDescription>
								{over && !canRestart(over.command)
									? "이 일은 다시 시작할 수 없어요. 용량을 줄인 뒤 다시 해 주세요."
									: "넘기면 남은 것을 이어서 올려요. 취소하면 올리지 않고 그대로 둬요."}
							</AlertDialogDescription>
						</AlertDialogHeader>
						<AlertDialogFooter>
							<AlertDialogCancel>취소</AlertDialogCancel>
							{over && canRestart(over.command) && (
								<Button onClick={restart}>넘겨도 돼요</Button>
							)}
						</AlertDialogFooter>
					</AlertDialogContent>
				</AlertDialog>
				<CloseAsk />
			</TooltipProvider>
		</Fail.Provider>
	);
}

/** 가운데 화면 틀. 다시 해 보기 때 새로 그리도록 key를 받는다. */
function Main({ children }: { children: React.ReactNode }) {
	return <div className="flex min-h-0 flex-1 flex-col">{children}</div>;
}

/** 실패를 사람 말로. 무엇이 안 됐고 무엇을 하면 되는지. */
function failed(job: Job): string {
	const first = job.problems.slice(0, 3).join(" / ");
	const more =
		job.problems.length > 3 ? ` 외 ${job.problems.length - 3}개` : "";
	return `다 하지 못했어요. ${first}${more}. 고친 뒤 다시 돌리면 남은 것만 이어서 해요.`;
}
