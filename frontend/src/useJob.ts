import { useCallback, useEffect, useState } from "react";
import { api, type Job } from "./api";

/** 서버에서 도는 일을 2초마다 읽는다. 끝나면 done을 한 번 부른다. */
export function useJob(done: (job: Job) => void) {
	const [job, setJob] = useState<Job | null>(null);
	const running = job !== null && job.code === null;

	useEffect(() => {
		api.job().then(setJob, () => setJob(null));
	}, []);

	useEffect(() => {
		if (!running) return;
		const timer = setInterval(async () => {
			const now = await api.job().catch(() => null);
			setJob(now);
			if (now && now.code !== null) done(now);
		}, 2000);
		return () => clearInterval(timer);
	}, [running, done]);

	const watch = useCallback(async () => {
		setJob(await api.job());
	}, []);

	return { job, running, watch };
}
