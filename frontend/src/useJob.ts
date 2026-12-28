import { useCallback, useEffect, useRef, useState } from "react";
import { api, type Job } from "./api";

/**
 * 서버에서 도는 일을 1초마다 읽는다. 끝나면 done을 한 번 부른다.
 *
 * 읽기에 실패하면(인터넷이 끊긴 때 등) 보던 것을 그대로 두고 다음에 다시 읽는다.
 */
export function useJob(done: (job: Job) => void) {
	const [job, setJob] = useState<Job | null>(null);
	const running = job !== null && job.code === null;
	const doneRef = useRef(done);
	doneRef.current = done;

	useEffect(() => {
		// 앱을 켰을 때 이미 도는 일이 있으면 보인다. 지난번에 끝난 일은 보이지 않는다
		api.job().then(
			(now) => setJob(now && now.code === null ? now : null),
			() => {},
		);
	}, []);

	useEffect(() => {
		if (!running) return;
		const timer = setInterval(async () => {
			let now: Job | null;
			try {
				now = await api.job();
			} catch {
				return;
			}
			setJob(now);
			if (now && now.code !== null) doneRef.current(now);
		}, 1000);
		return () => clearInterval(timer);
	}, [running]);

	/** 일을 시작한 뒤 부른다. 바로 한 번 읽어 진행 상황을 띄운다. */
	const watch = useCallback(async () => {
		try {
			const now = await api.job();
			setJob(now);
			if (now && now.code !== null) doneRef.current(now);
		} catch {
			// 다음 읽기에서 띄운다
		}
	}, []);

	/** 끝난 일의 진행 상황을 닫는다. */
	const close = useCallback(() => setJob(null), []);

	return { job, running, watch, close };
}
