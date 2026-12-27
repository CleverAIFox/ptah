import type { Answer } from "./api";

type Post = (answers: Answer[]) => Promise<string | null>;
type Finish = () => Promise<string | null>;

/**
 * 확인 필요에서 모은 답. 서버가 받은 것만 지운다.
 *
 * 다른 작업이 돌아 거절되면(409) 답과 도장 찍은 표시를 그대로 들고 있다가 다음에 다시 보낸다.
 */
export class Outbox {
	private answers: Answer[] = [];
	private stamped = false;

	get size(): number {
		return this.answers.length;
	}

	add(answer: Answer): void {
		this.answers.push(answer);
	}

	/** 도장을 찍은 곡이 있다. 보낼 때 가사부터 mp3까지 한 번 돌린다. */
	stamp(): void {
		this.stamped = true;
	}

	/** 모은 답을 보내고, 시작한 작업 이름을 돌려준다. 실패하면 던지고 아무것도 버리지 않는다. */
	async send(post: Post, finish: Finish): Promise<string | null> {
		const sent = this.answers.slice();
		let command: string | null = null;
		if (sent.length) {
			command = await post(sent);
			this.answers = this.answers.slice(sent.length);
		}
		if (this.stamped && !command) {
			command = await finish();
			this.stamped = false;
		}
		return command;
	}
}
