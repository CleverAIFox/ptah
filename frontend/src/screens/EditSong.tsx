import { CircleAlertIcon, FileAudioIcon, ImageIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { api, type Detail, type EditForm, Offline } from "@/api";
import { Button } from "@/components/ui/button";
import {
	Dialog,
	DialogContent,
	DialogDescription,
	DialogFooter,
	DialogHeader,
	DialogTitle,
} from "@/components/ui/dialog";
import { Field, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import {
	NativeSelect,
	NativeSelectOption,
} from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { Toggle } from "@/components/ui/toggle";
import { clock, seconds } from "@/lyrics";
import { Cover, said, useFail } from "@/parts";

function formOf(song: Detail): EditForm {
	return {
		title: song.title,
		artist: song.artist,
		album: song.album,
		length: clock(song.seconds),
		source: song.source,
		lyrics: song.raw,
		newArt: false,
		newMp3: false,
	};
}

/** 노래 고치기. 곡명, 가수, 앨범, 길이, 출처, 원본 가사. 새 앨범아트나 mp3는 저장할 때 고른다. */
export function EditSong({
	song,
	onClose,
	onSaved,
}: {
	song: Detail | null;
	onClose: () => void;
	onSaved: (did: string) => void;
}) {
	const fail = useFail();
	const [form, setForm] = useState<EditForm | null>(null);
	const [error, setError] = useState("");
	const [busy, setBusy] = useState(false);
	useEffect(() => {
		setForm(song && formOf(song));
		setError("");
	}, [song]);
	const set = (patch: Partial<EditForm>) =>
		setForm((f) => (f ? { ...f, ...patch } : f));

	const save = async () => {
		if (!song || !form) return;
		if (seconds(form.length) === null) {
			setError("길이는 4:23처럼 분:초로 적어 주세요.");
			return;
		}
		if (!form.title.trim() || !form.artist.trim()) {
			setError("곡명과 가수를 적어 주세요.");
			return;
		}
		setBusy(true);
		try {
			const { did } = await api.edit(song.id, form);
			onSaved(did);
		} catch (e) {
			if (e instanceof Offline) fail(e);
			else setError(said(e));
		} finally {
			setBusy(false);
		}
	};

	return (
		<Dialog open={song !== null} onOpenChange={(open) => !open && onClose()}>
			<DialogContent className="sm:max-w-2xl">
				<DialogHeader>
					<DialogTitle>노래 고치기</DialogTitle>
					<DialogDescription>
						곡명, 가수, 앨범, 길이를 고치면 확인 도장이 지워져요. 확인 필요에서
						다시 봐요.
					</DialogDescription>
				</DialogHeader>
				{song && form && (
					<div className="grid gap-6 sm:grid-cols-[180px_1fr]">
						<div className="flex flex-col gap-3">
							<Cover
								src={song.art}
								className="aspect-square w-full rounded-2xl"
							/>
							<Toggle
								variant="outline"
								pressed={form.newArt}
								onPressedChange={(on) => set({ newArt: on })}
							>
								<ImageIcon />
								{form.newArt ? "저장할 때 앨범아트 고르기" : "앨범아트 바꾸기"}
							</Toggle>
							<Toggle
								variant="outline"
								pressed={form.newMp3}
								onPressedChange={(on) => set({ newMp3: on })}
							>
								<FileAudioIcon />
								{form.newMp3 ? "저장할 때 mp3 고르기" : "mp3 바꾸기"}
							</Toggle>
						</div>
						<div className="grid grid-cols-2 gap-x-3 gap-y-4">
							<Field>
								<FieldLabel htmlFor="edit-title">곡명</FieldLabel>
								<Input
									id="edit-title"
									value={form.title}
									onChange={(e) => set({ title: e.target.value })}
								/>
							</Field>
							<Field>
								<FieldLabel htmlFor="edit-artist">가수</FieldLabel>
								<Input
									id="edit-artist"
									value={form.artist}
									onChange={(e) => set({ artist: e.target.value })}
								/>
							</Field>
							<div className="col-span-2 grid grid-cols-[1fr_88px_96px] gap-3">
								<Field>
									<FieldLabel htmlFor="edit-album">앨범</FieldLabel>
									<Input
										id="edit-album"
										value={form.album}
										onChange={(e) => set({ album: e.target.value })}
									/>
								</Field>
								<Field>
									<FieldLabel htmlFor="edit-length">길이</FieldLabel>
									<Input
										id="edit-length"
										className="tabular-nums"
										value={form.length}
										onChange={(e) => set({ length: e.target.value })}
									/>
								</Field>
								<Field>
									<FieldLabel htmlFor="edit-source">출처</FieldLabel>
									<NativeSelect
										id="edit-source"
										className="w-full"
										value={form.source}
										onChange={(e) =>
											set({ source: e.target.value as EditForm["source"] })
										}
									>
										<NativeSelectOption value="애플">애플</NativeSelectOption>
										<NativeSelectOption value="벅스">벅스</NativeSelectOption>
									</NativeSelect>
								</Field>
							</div>
							<Field className="col-span-2">
								<FieldLabel htmlFor="edit-lyrics">가사</FieldLabel>
								<Textarea
									id="edit-lyrics"
									className="h-52 leading-6"
									value={form.lyrics}
									onChange={(e) => set({ lyrics: e.target.value })}
								/>
							</Field>
						</div>
					</div>
				)}
				{error && (
					<p
						role="alert"
						className="flex items-center gap-2 font-medium text-destructive"
					>
						<CircleAlertIcon aria-hidden="true" className="size-4 shrink-0" />
						{error}
					</p>
				)}
				<DialogFooter>
					<Button variant="outline" onClick={onClose}>
						취소
					</Button>
					<Button disabled={busy} onClick={save}>
						{busy ? "저장하는 중" : "저장"}
					</Button>
				</DialogFooter>
			</DialogContent>
		</Dialog>
	);
}
