// 여러 화면이 쓰는 작은 부품: 앨범아트, 화면 머리, 닫기 물음, 새 판 알림.
import { SparklesIcon } from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";
import { api, type NewVersion } from "@/api";
import { Button } from "@/ui/button";
import {
	Dialog,
	DialogContent,
	DialogDescription,
	DialogFooter,
	DialogHeader,
	DialogTitle,
} from "@/ui/dialog";
import { SidebarTrigger } from "@/ui/sidebar";

/** 그림 주소는 이 서버의 앨범아트나 고른 파일(blob:)만 쓴다. 다른 것은 빈 그림. */
export const coverSrc = (src: string): string => {
	let url: URL;
	try {
		url = new URL(src, window.location.origin);
	} catch {
		return "";
	}
	const art =
		url.origin === window.location.origin &&
		url.pathname.startsWith("/api/art/");
	if (url.protocol === "blob:" || art) return encodeURI(decodeURI(url.href));
	return "";
};

/** 앨범아트. 서버가 DB에서 읽어 메모리에만 둔 그림을 준다. */
export const Cover = ({
	src,
	className = "",
}: {
	src?: string;
	className?: string;
}) =>
	src ? (
		<img
			src={coverSrc(src)}
			alt=""
			aria-hidden
			loading="lazy"
			decoding="async"
			draggable={false}
			className={`bg-muted block shrink-0 object-cover ring-1 ring-black/5 ring-inset dark:ring-white/10 ${className}`}
		/>
	) : (
		<span
			aria-hidden
			className={`bg-muted block shrink-0 ring-1 ring-black/5 ring-inset dark:ring-white/10 ${className}`}
		/>
	);

/** 화면 머리. 제목, 짧은 설명, 오른쪽 단추들. */
export const Bar = ({
	title,
	sub,
	children,
}: {
	title: string;
	sub?: string;
	children?: ReactNode;
}) => (
	<header className="flex h-16 shrink-0 items-center gap-3 px-6">
		<SidebarTrigger className="-ml-2 md:hidden" />
		<div className="flex min-w-0 items-baseline gap-2.5">
			<h1 className="text-xl font-semibold tracking-tight whitespace-nowrap">
				{title}
			</h1>
			{sub && (
				<span className="text-muted-foreground hidden truncate text-[13px] xl:block">
					{sub}
				</span>
			)}
		</div>
		<div className="ml-auto flex min-w-0 items-center gap-2">{children}</div>
	</header>
);

declare global {
	interface Window {
		/** 앱이 창을 닫으려 할 때 하던 일이 있으면 부른다(app.py). */
		ptahAskClose?: (doing: string) => void;
	}
}

/** 일하는 중에 창을 닫으면 묻는다. */
export function CloseAsk() {
	const [doing, setDoing] = useState<string | null>(null);
	const [chosen, setChosen] = useState("");
	useEffect(() => {
		window.ptahAskClose = (d) => {
			setChosen("");
			setDoing(d);
		};
		return () => {
			window.ptahAskClose = undefined;
		};
	}, []);
	const pick = async (when: "after" | "now" | "cancel") => {
		await api.quit(when).catch(() => undefined);
		if (when === "cancel") setDoing(null);
		else
			setChosen(
				when === "after"
					? "끝나면 꺼요. 그동안 창을 써도 돼요"
					: "멈추는 중이에요. 끝난 곡은 남아요",
			);
	};
	return (
		<Dialog
			open={doing !== null}
			onOpenChange={(open) => {
				if (open) return;
				if (chosen) setDoing(null);
				else void pick("cancel");
			}}
		>
			<DialogContent className="sm:max-w-md">
				<DialogHeader>
					<DialogTitle>{doing} 있어요. 끝나면 끌까요?</DialogTitle>
					<DialogDescription role={chosen ? "status" : undefined}>
						{chosen || "지금 멈춰도 끝난 곡은 남고, 다음에 켜면 이어서 해요."}
					</DialogDescription>
				</DialogHeader>
				<DialogFooter>
					{chosen ? (
						<Button variant="outline" onClick={() => setDoing(null)}>
							닫기
						</Button>
					) : (
						<>
							<Button variant="ghost" onClick={() => pick("cancel")}>
								취소
							</Button>
							<Button variant="outline" onClick={() => pick("now")}>
								지금 멈추기
							</Button>
							<Button onClick={() => pick("after")}>끝나면 끄기</Button>
						</>
					)}
				</DialogFooter>
			</DialogContent>
		</Dialog>
	);
}

/** 새 판 알림. 앱 창에서 켤 때 한 번 묻고, 있을 때만 왼쪽 아래에 보인다. */
export function NewVersionNote() {
	const [found, setFound] = useState<NewVersion | null>(null);
	const [said, setSaid] = useState("");
	const [busy, setBusy] = useState(false);
	useEffect(() => {
		api
			.inApp()
			.then((a) => (a.app ? api.update() : null))
			.then(setFound)
			.catch(() => undefined);
	}, []);
	if (!found?.new) return null;
	const install = async () => {
		setBusy(true);
		try {
			const done = await api.install();
			setSaid(
				done.ok
					? "바꿨어요. 창을 닫았다 다시 켜면 새 버전이에요"
					: `바꾸지 못했어요. 지금 앱은 그대로예요. ${done.why ?? ""}`,
			);
		} catch (e) {
			setSaid(
				`바꾸지 못했어요. 지금 앱은 그대로예요. ${e instanceof Error ? e.message : ""}`,
			);
		} finally {
			setBusy(false);
		}
	};
	return (
		<div
			role="status"
			className="bg-background ring-border flex flex-col gap-2 rounded-2xl p-3 text-[13px] ring-1"
		>
			<span className="flex items-center gap-2 font-medium">
				<SparklesIcon className="text-primary size-4" />
				{said || `새 버전이 있어요 (${found.now} → ${found.new})`}
			</span>
			{!said && (
				<Button size="sm" disabled={busy} onClick={install}>
					{busy ? "바꾸는 중" : "바꾸기"}
				</Button>
			)}
		</div>
	);
}

/** 바이트를 GB로. */
export const gb = (n: number) => `${(n / 1e9).toFixed(1)}GB`;
