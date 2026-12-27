import { type ClipboardEvent, useState } from "react";
import { api } from "../api";
import { clock } from "../lyrics";

const LIMIT = 1; // 길이 차이는 1초 미만이어야 한다(ADR-0003)

function seconds(length: string): number | null {
	const m = /^(\d{1,2}):([0-5]\d)$/.exec(length.trim());
	return m ? Number(m[1]) * 60 + Number(m[2]) : null;
}

async function toBase64(blob: Blob): Promise<string> {
	const bytes = new Uint8Array(await blob.arrayBuffer());
	let text = "";
	for (const b of bytes) text += String.fromCharCode(b);
	return btoa(text);
}

/** 한 곡 넣기. `노래.txt`의 한 줄과 같은 칸이고, 서버가 같은 규칙으로 읽는다. */
export function AddSong({ onSaved }: { onSaved: () => void }) {
	const [form, setForm] = useState({
		title: "",
		artist: "",
		album: "",
		length: "",
		source: "애플",
	});
	const [lyrics, setLyrics] = useState("");
	const [art, setArt] = useState<{ data: string; url: string } | null>(null);
	const [check, setCheck] = useState<{ file: string; note: string } | null>(
		null,
	);
	const [error, setError] = useState("");
	const [saving, setSaving] = useState(false);

	const set = (key: keyof typeof form) => (e: { target: { value: string } }) =>
		setForm({ ...form, [key]: e.target.value });

	// 칸을 떠난 뒤에만 본다. 쓰는 동안에는 틀렸다고 하지 않는다(ADR-0004)
	const look = async () => {
		const { title, artist, length } = form;
		if (!title || !artist) return;
		try {
			const got = await api.mp3(artist, title);
			const want = seconds(length);
			let note = "";
			if (got.seconds === null)
				note = `노래raw의 노래 폴더에 ${got.file}이 없어요.`;
			else if (length && want === null)
				note = "곡 길이는 분:초로 적어 주세요. 예: 3:39";
			else if (want !== null && Math.abs(got.seconds - want) >= LIMIT)
				note = `곡 길이가 ${Math.round(Math.abs(got.seconds - want))}초 달라요. mp3는 ${clock(got.seconds)}예요. 다른 판(라이브, 리믹스)이 아닌지 먼저 보세요.`;
			setCheck({ file: got.file, note });
		} catch (e) {
			setError(e instanceof Error ? e.message : String(e));
		}
	};

	const paste = async (e: ClipboardEvent) => {
		const item = [...e.clipboardData.items].find((i) =>
			i.type.startsWith("image/"),
		);
		const blob = item?.getAsFile();
		if (!blob) return;
		e.preventDefault();
		setArt({ data: await toBase64(blob), url: URL.createObjectURL(blob) });
	};

	const save = async () => {
		if (!art) {
			setError("앨범아트를 붙여 넣어 주세요");
			return;
		}
		setSaving(true);
		setError("");
		try {
			const got = await api.addSong({ ...form, lyrics, art: art.data });
			if (got.did === "그대로") setError("이미 같은 곡이 있어요");
			else onSaved();
		} catch (e) {
			setError(e instanceof Error ? e.message : String(e));
		} finally {
			setSaving(false);
		}
	};

	const field = (key: keyof typeof form, label: string, hint = "") => (
		<label className="field">
			<span className="label">{label}</span>
			<input
				value={form[key]}
				placeholder={hint}
				onChange={set(key)}
				onBlur={look}
			/>
		</label>
	);

	return (
		<main className="card narrow">
			<h1>어떤 곡을 넣을까요?</h1>
			<p className="muted">
				애플 뮤직 한국 웹의 표기 그대로 적어요. 없으면 벅스.
			</p>
			{field("title", "곡명")}
			{field("artist", "아티스트")}
			{field("album", "앨범")}
			{field("length", "곡 길이", "3:39")}
			<label className="field">
				<span className="label">출처</span>
				<select value={form.source} onChange={set("source")}>
					<option value="애플">애플</option>
					<option value="벅스">벅스</option>
				</select>
			</label>
			{check?.note && <p className="notice">{check.note}</p>}
			<label className="field">
				<span className="label">가사</span>
				<textarea
					rows={10}
					value={lyrics}
					onChange={(e) => setLyrics(e.target.value)}
				/>
			</label>
			<label className="field">
				<span className="label">앨범아트</span>
				<textarea
					className="paste"
					readOnly
					value=""
					placeholder="여기를 누르고 그림을 붙여 넣어요(⌘V)"
					onPaste={paste}
				/>
			</label>
			{art && <img className="art" src={art.url} alt="붙여 넣은 앨범아트" />}
			{check && (
				<p className="muted">
					저장될 파일 이름 <strong>{check.file}</strong>
				</p>
			)}
			{error && <p className="error">{error}</p>}
			<button
				type="button"
				className="button primary"
				disabled={saving}
				onClick={save}
			>
				저장
			</button>
		</main>
	);
}
