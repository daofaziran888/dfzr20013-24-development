"""班组锁定的纯领域规则：时间解析、时段重叠、重叠产能与资质覆盖。

所有时间统一规范化为 ``YYYY-MM-DD HH:MM`` 字符串后再比较；
时段按半开区间处理：``[start, end)``，首尾相接（如 10:00 结束与 10:00 开始）
不算重叠，因此不重叠时段可以复用同一批人。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

TIME_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d")


class CrewRuleError(ValueError):
    """输入或业务规则不满足时抛出，由服务层转成 ok=False 的业务回执。"""


def parse_dt(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    if value is None or str(value).strip() == "":
        raise CrewRuleError("施工时段不能为空")
    text = str(value).strip().replace("/", "-").replace("T", " ")
    for fmt in TIME_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise CrewRuleError(f"无法解析时间：{value!r}（支持 YYYY-MM-DD HH:MM）")


def norm_dt(value: Any) -> str:
    return parse_dt(value).strftime("%Y-%m-%d %H:%M")


def normalize_window(start: Any, end: Any) -> tuple[str, str, datetime, datetime]:
    start_text = norm_dt(start)
    end_text = norm_dt(end)
    start_dt = parse_dt(start_text)
    end_dt = parse_dt(end_text)
    if end_dt <= start_dt:
        raise CrewRuleError("施工结束时间必须晚于开始时间")
    return start_text, end_text, start_dt, end_dt


def intervals_overlap(
    start_a: datetime, end_a: datetime, start_b: datetime, end_b: datetime
) -> bool:
    """半开区间重叠判定；端点相接不算重叠。"""
    return start_a < end_b and start_b < end_a


def window_contains(
    outer_start: datetime, outer_end: datetime,
    inner_start: datetime, inner_end: datetime,
) -> bool:
    return outer_start <= inner_start and inner_end <= outer_end


def qualification_coverage(required: list[str] | None, offered: list[str] | None) -> list[str]:
    """返回需求中承诺未覆盖的资质缺口。"""
    offered_set = {str(item).strip() for item in (offered or []) if str(item).strip()}
    return [item for item in (required or []) if str(item).strip() and str(item).strip() not in offered_set]


def active_overlapping_locks(
    locks: list[dict[str, Any]],
    team_id: int,
    window_start: datetime,
    window_end: datetime,
    *,
    exclude_application_id: int | None = None,
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for lock in locks:
        if lock.get("status") != "生效":
            continue
        if lock.get("team_id") != team_id:
            continue
        if exclude_application_id is not None and lock.get("application_id") == exclude_application_id:
            continue
        try:
            lock_start = parse_dt(lock.get("window_start"))
            lock_end = parse_dt(lock.get("window_end"))
        except CrewRuleError:
            continue
        if intervals_overlap(window_start, window_end, lock_start, lock_end):
            result.append(lock)
    return result


def evaluate_capacity(
    commitment: dict[str, Any] | None,
    locks: list[dict[str, Any]],
    window_start: Any,
    window_end: Any,
    required_headcount: int,
    *,
    exclude_application_id: int | None = None,
) -> dict[str, Any]:
    """核对某申请窗口在同一班组重叠时段上的承诺人数约束。

    硬规则：同一班组在重叠时段的实际锁定人数之和 + 本申请需求
    不得超过当前有效承诺的能到场人数。
    """
    start_text, end_text, start_dt, end_dt = normalize_window(window_start, window_end)
    required = int(required_headcount)
    if required <= 0:
        raise CrewRuleError("需求搭建人数必须大于 0")
    if commitment is None:
        return {
            "window_start": start_text,
            "window_end": end_text,
            "capacity": 0,
            "required": required,
            "overlap_locked": [],
            "overlap_used": 0,
            "remaining": 0,
            "sufficient": False,
            "reasons": ["班组没有有效的布场人力承诺"],
        }
    capacity = int(commitment.get("headcount") or 0)
    overlapping = active_overlapping_locks(
        locks,
        int(commitment["team_id"]),
        start_dt,
        end_dt,
        exclude_application_id=exclude_application_id,
    )
    used = sum(int(lock.get("headcount") or 0) for lock in overlapping)
    remaining = capacity - used
    reasons: list[str] = []
    missing_quals = qualification_coverage(
        None, commitment.get("qualifications")
    )  # 资质覆盖由调用方结合申请需求判断
    if required > capacity:
        reasons.append(
            f"本任务需求 {required} 人，超过当前有效承诺能到场的 {capacity} 人"
        )
    if used + required > capacity:
        reasons.append(
            f"重叠时段已锁定 {used} 人，本任务还需 {required} 人，"
            f"合计 {used + required} 人，超过承诺能到场的 {capacity} 人"
        )
    return {
        "window_start": start_text,
        "window_end": end_text,
        "capacity": capacity,
        "required": required,
        "overlap_locked": [
            {
                "lock_id": lock.get("id"),
                "lock_code": lock.get("code"),
                "application_code": lock.get("application_code"),
                "headcount": int(lock.get("headcount") or 0),
                "window_start": lock.get("window_start"),
                "window_end": lock.get("window_end"),
                "commitment_id": lock.get("commitment_id"),
            }
            for lock in overlapping
        ],
        "overlap_used": used,
        "remaining": remaining,
        "sufficient": not reasons,
        "reasons": reasons,
        "missing_qualifications": missing_quals,
    }
