import { cn } from "cn";
import { ImageIcon } from "lucide-react";
import { createContext, type ReactNode, useContext, useState } from "react";
import { SidebarTrigger } from "@/components/ui/sidebar";

/** 화면을 만들 때 aind의 고정 커밋에서 받아 넣은 로고(brand.ts). 인터넷 없이도 뜬다. */
const LOGO = "/brand/ptah";

/** 로고. 어두운 화면에서는 어두운 판을 쓴다(운영체제를 따른다). */
export function Logo({ className }: { className?: string }) {
	return (
		<picture>
			<source
				srcSet={`${LOGO}-dark.svg`}
				media="(prefers-color-scheme: dark)"
			/>
			<img src={`${LOGO}-light.svg`} alt="" className={className} />
		</picture>
	);
}

/** 앨범아트. 화면에 들어올 때 받는다. 못 받으면 빈 판에 그림 표시를 둔다. */
export function Cover({ src, className }: { src: string; className?: string }) {
	const [broken, setBroken] = useState(false);
	const look = cn(
		"block shrink-0 bg-muted object-cover outline-1 -outline-offset-1 outline-black/5 dark:outline-white/10",
		className,
	);
	if (broken || !src)
		return (
			<span
				aria-hidden="true"
				className={cn(
					look,
					"flex items-center justify-center text-muted-foreground",
				)}
			>
				<ImageIcon className="size-1/3 max-h-8 max-w-8" />
			</span>
		);
	return (
		<img
			src={src}
			alt=""
			loading="lazy"
			decoding="async"
			className={look}
			onError={() => setBroken(true)}
		/>
	);
}

/** 화면 머리. 제목, 작은 설명, 오른쪽 단추들. 좁은 창에서는 메뉴 단추가 붙는다. */
export function Bar({
	title,
	sub,
	children,
}: {
	title: string;
	sub?: string;
	children?: ReactNode;
}) {
	return (
		<header className="flex h-16 shrink-0 items-center gap-3 px-6">
			<SidebarTrigger className="-ml-2 md:hidden" />
			<div className="flex min-w-0 items-baseline gap-2.5">
				<h1 className="text-xl font-semibold tracking-tight whitespace-nowrap">
					{title}
				</h1>
				{sub && (
					<span className="hidden truncate text-[13px] text-muted-foreground xl:block">
						{sub}
					</span>
				)}
			</div>
			<div className="ml-auto flex min-w-0 items-center gap-2">{children}</div>
		</header>
	);
}

/** 실패를 알리는 곳. 인터넷이 끊긴 것(`Offline`)은 앱이 따로 받아 다시 해 보기를 보인다. */
export const Fail = createContext<(e: unknown) => void>(() => {});

export function useFail() {
	return useContext(Fail);
}

/** 예외를 사람이 읽을 한 줄로. */
export function said(e: unknown): string {
	return e instanceof Error ? e.message : String(e);
}

/**
 * 서버가 보낸 말. 서버는 파일 이름 모양을 `가수-곡명.mp3`처럼 백틱으로 감싸 보낸다.
 * 화면에는 백틱을 보이지 않고 그 부분을 고정폭 글꼴로 보인다.
 */
export function Said({ text }: { text: string }) {
	const parts = text.split("`");
	if (parts.length % 2 === 0) return <>{text}</>; // 짝이 맞지 않으면 그대로
	return (
		<>
			{parts.map((part, i) =>
				i % 2 ? (
					// biome-ignore lint/suspicious/noArrayIndexKey: 한 문장을 나눈 조각이라 자리가 곧 이름이다
					<code key={i} className="font-mono text-[0.92em]">
						{part}
					</code>
				) : (
					part
				),
			)}
		</>
	);
}
