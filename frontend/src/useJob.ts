import { useCallback, useEffect, useState } from "react";
import { api, type Job } from "./api";

/** 서버에서 도는 명령의 진행을 1초마다 읽는다. 끝나면 done을 부른다. */
export function useJob(done: () => void) {
	const [job, setJob] = useState<Job | null>(null);
	const [error, setError] = useState("");
	const running = job !== null && job.code === null;

	useEffect(() => {
		if (!running) return;
		const timer = setInterval(async () => {
			const now = await api.job().catch(() => null);
			setJob(now);
			if (now && now.code !== null) done();
		}, 1000);
		return () => clearInterval(timer);
	}, [running, done]);

	const begin = useCallback(async (start: () => Promise<unknown>) => {
		setError("");
		try {
			await start();
			setJob(await api.job());
		} catch (e) {
			setError(e instanceof Error ? e.message : String(e));
		}
	}, []);

	return { job, running, error, begin };
}
