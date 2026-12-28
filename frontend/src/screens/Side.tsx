import {
	CircleAlertIcon,
	LibraryIcon,
	PlusIcon,
	SettingsIcon,
	TriangleAlertIcon,
} from "lucide-react";
import { useMemo } from "react";
import type { Job, Song, Status } from "@/api";
import {
	Sidebar,
	SidebarContent,
	SidebarFooter,
	SidebarGroup,
	SidebarGroupContent,
	SidebarGroupLabel,
	SidebarHeader,
	SidebarMenu,
	SidebarMenuBadge,
	SidebarMenuButton,
	SidebarMenuItem,
	useSidebar,
} from "@/components/ui/sidebar";
import { gb, topArtists } from "@/lyrics";
import { Cover, Logo } from "@/parts";
import { Working } from "./Working";

export type View = "library" | "add" | "review" | "settings";

/** 왼쪽 메뉴. 보관함, 노래 넣기, 확인 필요, 많이 담은 가수 여섯, 아래에 설정과 진행 상황. */
export function Side({
	view,
	q,
	go,
	songs,
	status,
	job,
	onStop,
	onClose,
}: {
	view: View;
	q: string;
	go: (view: View, q?: string) => void;
	songs: Song[] | null;
	status: Status | null;
	job: Job | null;
	onStop: () => Promise<void>;
	onClose: () => void;
}) {
	const { setOpenMobile } = useSidebar();
	const to = (next: View, query = "") => {
		go(next, query);
		setOpenMobile(false);
	};
	const top = useMemo(() => {
		const list = songs ?? [];
		const art = new Map<string, string>();
		for (const s of list) if (!art.has(s.artist)) art.set(s.artist, s.art);
		return topArtists(
			list.map((s) => s.artist),
			6,
		).map(([name, n]) => ({ name, n, art: art.get(name) ?? "" }));
	}, [songs]);
	const byArtist = view === "library" && top.some((a) => a.name === q);
	const review = status?.review ?? 0;
	const usage = status?.usage;
	return (
		<Sidebar>
			<SidebarHeader className="px-4 pt-4">
				<div className="flex items-center gap-2.5">
					<Logo className="size-8 rounded-lg" />
					<span className="text-base font-semibold">Ptah</span>
				</div>
			</SidebarHeader>
			<SidebarContent>
				<SidebarGroup>
					<SidebarGroupContent>
						<SidebarMenu>
							<SidebarMenuItem>
								<SidebarMenuButton
									isActive={view === "library" && !byArtist}
									onClick={() => to("library")}
								>
									<LibraryIcon />
									<span>보관함</span>
								</SidebarMenuButton>
								{songs && (
									<SidebarMenuBadge className="text-muted-foreground tabular-nums">
										{songs.length}
									</SidebarMenuBadge>
								)}
							</SidebarMenuItem>
							<SidebarMenuItem>
								<SidebarMenuButton
									isActive={view === "add"}
									onClick={() => to("add")}
								>
									<PlusIcon />
									<span>노래 넣기</span>
								</SidebarMenuButton>
							</SidebarMenuItem>
							{(review > 0 || view === "review") && (
								<SidebarMenuItem>
									<SidebarMenuButton
										isActive={view === "review"}
										onClick={() => to("review")}
									>
										<CircleAlertIcon />
										<span>확인 필요</span>
									</SidebarMenuButton>
									{review > 0 && (
										<SidebarMenuBadge className="font-semibold text-warn tabular-nums peer-hover/menu-button:text-warn peer-data-active/menu-button:text-warn">
											{review}
										</SidebarMenuBadge>
									)}
								</SidebarMenuItem>
							)}
						</SidebarMenu>
					</SidebarGroupContent>
				</SidebarGroup>
				{top.length > 0 && (
					<SidebarGroup>
						<SidebarGroupLabel>많이 담은 가수</SidebarGroupLabel>
						<SidebarGroupContent>
							<SidebarMenu>
								{top.map((a) => (
									<SidebarMenuItem key={a.name}>
										<SidebarMenuButton
											isActive={view === "library" && q === a.name}
											onClick={() => to("library", a.name)}
										>
											<Cover src={a.art} className="size-5 rounded-full" />
											<span>{a.name}</span>
										</SidebarMenuButton>
										<SidebarMenuBadge className="text-muted-foreground tabular-nums">
											{a.n}
										</SidebarMenuBadge>
									</SidebarMenuItem>
								))}
							</SidebarMenu>
						</SidebarGroupContent>
					</SidebarGroup>
				)}
			</SidebarContent>
			<SidebarFooter className="gap-3 p-3">
				<SidebarMenu>
					<SidebarMenuItem>
						<SidebarMenuButton
							isActive={view === "settings"}
							onClick={() => to("settings")}
						>
							<SettingsIcon />
							<span>설정</span>
						</SidebarMenuButton>
					</SidebarMenuItem>
				</SidebarMenu>
				{usage && usage.bytes > usage.warn && (
					<p
						role="status"
						className="flex gap-2 rounded-2xl bg-background p-3 text-xs ring-1 ring-border"
					>
						<TriangleAlertIcon
							aria-hidden="true"
							className="size-4 shrink-0 text-warn"
						/>
						<span>
							용량을 {gb(usage.bytes)} 썼어요. {gb(usage.block)}를 넘으면 올리기
							전에 물어요.
						</span>
					</p>
				)}
				{job && <Working job={job} onStop={onStop} onClose={onClose} />}
			</SidebarFooter>
		</Sidebar>
	);
}
