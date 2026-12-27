import { type DragEvent, useEffect, useRef, useState } from "react";
import { api, base64, type Detail, type SongForm } from "../api";
import { clock, seconds } from "../lyrics";

const LIMIT = 1; // mp3와 1초 이상 다르면 알린다(ADR-0003)

/** 파일의 길이(초)를 브라우저로 읽는다. */
function duration(file: File): Promise<number | null> {
	return new Promise((done) => {
		const audio = new Audio();
		const url = URL.createObjectURL(file);
		audio.preload = "metadata";
		audio.onloadedmetadata = () => {
			URL.revokeObjectURL(url);
			done(Number.isFinite(audio.duration) ? audio.duration : null);
		};
		audio.onerror = () => {
			URL.revokeObjectURL(url);
			done(null);
		};
		audio.src = url;
	});
}

/** 노래 넣기와 고치기. 한 화면에 다 있다. */
export function AddSong({
	song,
	onDone,
	onCancel,
	onImport,
}: {
	song: Detail | null;
	onDone: (said: string) => void;
	onCancel: () => void;
	onImport: () => void;
}) {
	const [f, setF] = useState<SongForm>(
		song
			? {
					title: song.title,
					artist: song.artist,
					album: song.album,
					length: clock(song.seconds),
					lyrics: song.raw,
				}
			: { title: "", artist: "", album: "", length: "", lyrics: "" },
	);
	const [art, setArt] = useState<{ data: string; url: string } | null>(null);
	const [mp3, setMp3] = useState<{ file: File; seconds: number | null } | null>(
		null,
	);
	const [found, setFound] = useState<number | null>(song ? song.seconds : null);
	const [error, setError] = useState("");
	const [saving, setSaving] = useState(false);
	const picker = useRef<HTMLInputElement>(null);

	// 화면 어디서든 그림을 붙여 넣으면 앨범아트가 된다
	useEffect(() => {
		const paste = async (e: ClipboardEvent) => {
			const item = [...(e.clipboardData?.items ?? [])].find((i) =>
				i.type.startsWith("image/"),
			);
			const blob = item?.getAsFile();
			if (!blob) return;
			e.preventDefault();
			setArt({ data: await base64(blob), url: URL.createObjectURL(blob) });
		};
		window.addEventListener("paste", paste);
		return () => window.removeEventListener("paste", paste);
	}, []);

	const set = (key: keyof SongForm) => (e: { target: { value: string } }) =>
		setF({ ...f, [key]: e.target.value });

	// 놓은 파일이 없으면 가져올 곳의 노래 폴더에서 같은 이름의 mp3를 찾는다
	const look = async () => {
		if (mp3 || song || !f.title || !f.artist) return;
		const got = await api.mp3(f.artist, f.title).catch(() => null);
		setFound(got?.seconds ?? null);
	};

	const takeMp3 = async (file: File | undefined) => {
		if (!file) return;
		if (!file.name.toLowerCase().endsWith(".mp3")) {
			setError("mp3 파일만 넣을 수 있어요");
			return;
		}
		setError("");
		setMp3({ file, seconds: await duration(file) });
	};
	const takeArt = async (file: File | undefined) => {
		if (!file?.type.startsWith("image/")) return;
		setArt({ data: await base64(file), url: URL.createObjectURL(file) });
	};
	const drop = (take: (file: File | undefined) => void) => (e: DragEvent) => {
		e.preventDefault();
		take(e.dataTransfer.files[0]);
	};

	const real = mp3?.seconds ?? found;
	const want = seconds(f.length);
	const off = real !== null && want !== null && Math.abs(real - want) >= LIMIT;

	const save = async () => {
		setError("");
		if (!f.title || !f.artist || !f.album)
			return setError("곡명, 가수, 앨범을 적어 주세요");
		if (want === null) return setError("길이는 분:초로 적어 주세요. 예: 3:39");
		if (!song && !art) return setError("앨범아트를 붙여 넣어 주세요");
		setSaving(true);
		try {
			const sound = mp3 ? await base64(mp3.file) : null;
			if (song) {
				await api.edit(song.id, f, art?.data ?? null, sound);
				onDone("✓ 고쳤어요. 확인 필요에서 한 번 더 봐 주세요");
			} else {
				if (sound) await api.putMp3(f.artist, f.title, sound);
				await api.add(f, art?.data ?? "");
				onDone("넣었어요. 확인 필요에서 맞는지 봐 주면 가사를 다듬어요");
			}
		} catch (e) {
			setError(e instanceof Error ? e.message : String(e));
		} finally {
			setSaving(false);
		}
	};

	const artUrl = art?.url ?? song?.art;
	return (
		<main className="add">
			<div className="card add-card">
				<div className="add-side">
					<button
						type="button"
						className="drop art-drop"
						onDragOver={(e) => e.preventDefault()}
						onDrop={drop(takeArt)}
						aria-label="앨범아트. 그림을 붙여 넣거나 끌어다 놓기"
					>
						{artUrl ? (
							<img src={artUrl} alt="앨범아트" />
						) : (
							<span>
								<strong>앨범아트</strong>
								<br />
								여기에 붙여 넣기
							</span>
						)}
					</button>
					<button
						type="button"
						className="drop file-drop"
						onClick={() => picker.current?.click()}
						onDragOver={(e) => e.preventDefault()}
						onDrop={drop(takeMp3)}
					>
						<strong>{mp3 ? "✓ mp3를 넣었어요" : "mp3 파일"}</strong>
						<br />
						{mp3
							? mp3.seconds !== null
								? clock(mp3.seconds)
								: "길이를 읽지 못했어요"
							: song
								? "바꾸려면 다시 놓기"
								: "여기에 끌어다 놓기"}
					</button>
					<input
						ref={picker}
						type="file"
						accept=".mp3,audio/mpeg"
						hidden
						onChange={(e) => takeMp3(e.target.files?.[0])}
					/>
				</div>
				<div className="add-form">
					<div className="add-head">
						<h1>{song ? "노래 고치기" : "어떤 노래인가요?"}</h1>
						{!song && (
							<button type="button" className="link" onClick={onImport}>
								폴더째 가져오기
							</button>
						)}
					</div>
					<label className="field">
						곡명
						<input value={f.title} onChange={set("title")} onBlur={look} />
					</label>
					<label className="field">
						가수
						<input value={f.artist} onChange={set("artist")} onBlur={look} />
					</label>
					<div className="field-row">
						<label className="field grow">
							앨범
							<input value={f.album} onChange={set("album")} />
						</label>
						<label className="field short">
							길이
							<input
								value={f.length}
								onChange={set("length")}
								placeholder="3:39"
							/>
						</label>
					</div>
					{off && real !== null && (
						<p className="notice">
							! 넣은 파일은 {clock(real)}이에요. 라이브나 다른 버전이 아닌지 봐
							주세요.
						</p>
					)}
					<label className="field">
						가사
						<textarea
							rows={6}
							value={f.lyrics}
							onChange={set("lyrics")}
							placeholder="그대로 붙여 넣으면 돼요. 띄어쓰기와 줄은 알아서 다듬어요."
						/>
					</label>
					{error && (
						<p className="error" role="alert">
							{error}
						</p>
					)}
					<div className="form-buttons">
						<button type="button" className="button plain" onClick={onCancel}>
							취소
						</button>
						<button
							type="button"
							className="button primary large"
							disabled={saving}
							onClick={save}
						>
							{saving ? "저장하고 있어요" : "저장"}
						</button>
					</div>
				</div>
			</div>
		</main>
	);
}
