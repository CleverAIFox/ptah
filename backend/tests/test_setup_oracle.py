"""앱 정책 문장 시험. 진짜 오라클에는 붙지 않는다."""

from __future__ import annotations

from ptah import setup_oracle


def test_every_policy_line_is_narrowed() -> None:
    lines = setup_oracle._policy_lines("ptah")
    bucket = f"target.bucket.name = '{setup_oracle.BUCKET}'"
    for line in lines:
        assert " where " in line  # 조건 없는 문장은 없다
        assert bucket in line or "request.operation" in line
    reads = [ln for ln in lines if "read buckets" in ln]
    # 나눠 올리기 목록(ListMultipartUploads)만 연다. 버킷 목록(BUCKET_INSPECT)은 아니다
    assert len(reads) == 1 and "request.permission = 'BUCKET_READ'" in reads[0]
    assert not [ln for ln in lines if "manage buckets" in ln or "BUCKET_INSPECT" in ln]
