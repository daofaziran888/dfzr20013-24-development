"""班组可兑现排期锁定的持久化示例场景。

场景与需求叙述一一对应：

- 供应商报价单 VEND-20261205-01 给出布场班组 CREW-HJ-01 的报价：
  报价班组人数 8 人、服务时段 2026-12-05 08:00-18:00、现场资质
  （高空作业证 / 低压电工证），报价班组 8 名成员 W01-W08。
- 供应商已确认第一项布场人力承诺 CMT-HJ01-V1（8 人，有效）——即“旧承诺”。
- 两个布置任务 A（主仪式厅，08:00-14:00，需 6 人）与 B（迎宾区，
  10:00-16:00，需 6 人）同时提交，申请均为“待回执”（等待可施工回执），
  两个时段在 10:00-14:00 重叠。
- 另有一笔 2026-12-01 已开工的前期预搭建 APP-C，锁定在旧承诺 C1 下，
  W01/W02/W03 已实际签到，W04 工位尚未施工，用于保留实际签到与
  替班/重复回签规则的核对。

运行时的“8 人更正为 6 人”由 POST /api/crew-lock/commitments/1/correct
完成：C1 置为已更正并保留全部实际使用记录，新承诺 C2（6 人）成为唯一有效承诺。
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any

TEAM_ID = 1
QUOTE_ID = 4
QUOTE_NO = "VEND-20261205-01"
TEAM_CODE = "CREW-HJ-01"

QUOTED_WINDOW_START = "2026-12-05 08:00"
QUOTED_WINDOW_END = "2026-12-05 18:00"
QUOTED_QUALIFICATIONS = ["高空作业证", "低压电工证"]

CREW_MEMBERS: list[dict[str, Any]] = [
    {"member_id": "W01", "name": "周大力", "qualifications": ["高空作业证", "低压电工证"]},
    {"member_id": "W02", "name": "王芳", "qualifications": ["高空作业证"]},
    {"member_id": "W03", "name": "李建国", "qualifications": ["高空作业证", "低压电工证"]},
    {"member_id": "W04", "name": "张敏", "qualifications": ["高空作业证"]},
    {"member_id": "W05", "name": "刘伟", "qualifications": ["低压电工证"]},
    {"member_id": "W06", "name": "陈静", "qualifications": ["高空作业证"]},
    {"member_id": "W07", "name": "赵强", "qualifications": ["高空作业证"]},
    {"member_id": "W08", "name": "孙丽", "qualifications": ["低压电工证"]},
]


def _seed_collections() -> dict[str, list[dict[str, Any]]]:
    teams = [
        {
            "id": TEAM_ID,
            "code": TEAM_CODE,
            "name": "宏匠布场一班",
            "vendor_name": "宏匠会展服务有限公司",
            "quote_module": "vendor_quote",
            "quote_id": QUOTE_ID,
            "quote_no": QUOTE_NO,
            "quoted_headcount": 8,
            "window_start": QUOTED_WINDOW_START,
            "window_end": QUOTED_WINDOW_END,
            "qualifications": list(QUOTED_QUALIFICATIONS),
            "members": deepcopy(CREW_MEMBERS),
            "created_at": "2026-12-02 08:30:00",
            "remark": (
                "供应商报价单 VEND-20261205-01 对应的布场班组报价："
                "报价8人、服务时段2026-12-05 08:00-18:00、"
                "现场资质要求高空作业证/低压电工证。"
            ),
        }
    ]

    commitments = [
        {
            "id": 1,
            "code": "CMT-HJ01-V1",
            "team_id": TEAM_ID,
            "version": 1,
            "quote_ref": {"module": "vendor_quote", "id": QUOTE_ID, "no": QUOTE_NO},
            "headcount": 8,
            "quoted_headcount": 8,
            "window_start": QUOTED_WINDOW_START,
            "window_end": QUOTED_WINDOW_END,
            "qualifications": list(QUOTED_QUALIFICATIONS),
            "member_ids": [m["member_id"] for m in CREW_MEMBERS],
            "members": deepcopy(CREW_MEMBERS),
            "status": "有效",
            "source": "供应商确认布场人力承诺",
            "reason": "按报价班组8人确认能到场搭建人数",
            "created_at": "2026-12-02 08:40:00",
            "based_on": None,
            "superseded_by": None,
        }
    ]

    applications = [
        {
            "id": 1,
            "code": "APP-A",
            "name": "布置任务A · 主仪式厅搭建",
            "team_id": TEAM_ID,
            "schedule_module": "rehearsal_schedule",
            "schedule_entry_id": 4,
            "quote_id": QUOTE_ID,
            "window_start": "2026-12-05 08:00",
            "window_end": "2026-12-05 14:00",
            "required_headcount": 6,
            "required_qualifications": ["高空作业证"],
            "status": "待回执",
            "commitment_id": None,
            "lock_id": None,
            "receipt": None,
            "original_window": {
                "start": "2026-12-05 08:00",
                "end": "2026-12-05 14:00",
            },
            "rescheduled": False,
            "submitted_at": "2026-12-02 09:00:00",
            "confirmed_at": None,
            "last_check": None,
            "note": "与布置任务B同时提交，两份申请均在等可施工回执。",
            "events": [
                {
                    "at": "2026-12-02 09:00:00",
                    "action": "提交布置申请",
                    "detail": "两个布置任务同时提交，等待可施工回执。",
                }
            ],
        },
        {
            "id": 2,
            "code": "APP-B",
            "name": "布置任务B · 迎宾区与签到区布置",
            "team_id": TEAM_ID,
            "schedule_module": "rehearsal_schedule",
            "schedule_entry_id": 5,
            "quote_id": QUOTE_ID,
            "window_start": "2026-12-05 10:00",
            "window_end": "2026-12-05 16:00",
            "required_headcount": 6,
            "required_qualifications": ["高空作业证"],
            "status": "待回执",
            "commitment_id": None,
            "lock_id": None,
            "receipt": None,
            "original_window": {
                "start": "2026-12-05 10:00",
                "end": "2026-12-05 16:00",
            },
            "rescheduled": False,
            "submitted_at": "2026-12-02 09:00:00",
            "confirmed_at": None,
            "last_check": None,
            "note": "与布置任务A同时提交，两份申请均在等可施工回执。",
            "events": [
                {
                    "at": "2026-12-02 09:00:00",
                    "action": "提交布置申请",
                    "detail": "两个布置任务同时提交，等待可施工回执。",
                }
            ],
        },
        {
            "id": 3,
            "code": "APP-C",
            "name": "前期预搭建 · 桁架与灯光位（已开工）",
            "team_id": TEAM_ID,
            "schedule_module": "decoration",
            "schedule_entry_id": None,
            "quote_id": QUOTE_ID,
            "window_start": "2026-12-01 08:00",
            "window_end": "2026-12-01 18:00",
            "required_headcount": 4,
            "required_qualifications": list(QUOTED_QUALIFICATIONS),
            "status": "已开工",
            "commitment_id": 1,
            "lock_id": 1,
            "receipt": {
                "no": "SG-APP-C-001",
                "issued_at": "2026-11-29 10:05:00",
                "commitment_id": 1,
                "commitment_code": "CMT-HJ01-V1",
                "commitment_version": 1,
                "team_code": TEAM_CODE,
                "headcount": 4,
                "window_start": "2026-12-01 08:00",
                "window_end": "2026-12-01 18:00",
                "qualifications": list(QUOTED_QUALIFICATIONS),
            },
            "original_window": {
                "start": "2026-12-01 08:00",
                "end": "2026-12-01 18:00",
            },
            "rescheduled": False,
            "submitted_at": "2026-11-28 14:00:00",
            "confirmed_at": "2026-11-29 10:05:00",
            "last_check": {"ok": True, "at": "2026-11-29 10:05:00"},
            "note": "已开工班组，W01/W02/W03 保留实际签到；W04 尚未施工，可安排替班。",
            "events": [
                {"at": "2026-11-28 14:00:00", "action": "提交布置申请", "detail": "前期预搭建任务提交。"},
                {"at": "2026-11-29 10:05:00", "action": "确认排期", "detail": "按旧承诺 CMT-HJ01-V1 锁定4人，开具可施工回执 SG-APP-C-001。"},
                {"at": "2026-12-01 08:05:00", "action": "班组开工", "detail": "W01 周大力 现场签到，班组开工。"},
            ],
        },
    ]

    locks = [
        {
            "id": 1,
            "code": "LOCK-APP-C-001",
            "application_id": 3,
            "application_code": "APP-C",
            "team_id": TEAM_ID,
            "commitment_id": 1,
            "headcount": 4,
            "window_start": "2026-12-01 08:00",
            "window_end": "2026-12-01 18:00",
            "status": "生效",
            "commitment_triple": {
                "quote_no": QUOTE_NO,
                "quoted_headcount": 8,
                "commitment_headcount": 8,
                "window_start": QUOTED_WINDOW_START,
                "window_end": QUOTED_WINDOW_END,
                "qualifications": list(QUOTED_QUALIFICATIONS),
                "commitment_code": "CMT-HJ01-V1",
                "commitment_version": 1,
            },
            "slots": [
                {"slot_no": 1, "planned_member_id": "W01", "planned_name": "周大力",
                 "state": "已签到", "actual_member_id": "W01", "actual_name": "周大力", "checkin_id": 1},
                {"slot_no": 2, "planned_member_id": "W02", "planned_name": "王芳",
                 "state": "已签到", "actual_member_id": "W02", "actual_name": "王芳", "checkin_id": 2},
                {"slot_no": 3, "planned_member_id": "W03", "planned_name": "李建国",
                 "state": "已签到", "actual_member_id": "W03", "actual_name": "李建国", "checkin_id": 3},
                {"slot_no": 4, "planned_member_id": "W04", "planned_name": "张敏",
                 "state": "待签到", "actual_member_id": None, "actual_name": None, "checkin_id": None},
            ],
            "created_at": "2026-11-29 10:05:00",
        }
    ]

    checkins = [
        {"id": 1, "code": "CI-0001", "team_id": TEAM_ID, "commitment_id": 1,
         "application_id": 3, "lock_id": 1, "slot_no": 1,
         "member_id": "W01", "member_name": "周大力", "kind": "签到",
         "replaces_member_id": None, "at": "2026-12-01 08:05:00",
         "duplicate": False, "note": "现场实际签到"},
        {"id": 2, "code": "CI-0002", "team_id": TEAM_ID, "commitment_id": 1,
         "application_id": 3, "lock_id": 1, "slot_no": 2,
         "member_id": "W02", "member_name": "王芳", "kind": "签到",
         "replaces_member_id": None, "at": "2026-12-01 08:07:00",
         "duplicate": False, "note": "现场实际签到"},
        {"id": 3, "code": "CI-0003", "team_id": TEAM_ID, "commitment_id": 1,
         "application_id": 3, "lock_id": 1, "slot_no": 3,
         "member_id": "W03", "member_name": "李建国", "kind": "签到",
         "replaces_member_id": None, "at": "2026-12-01 08:10:00",
         "duplicate": False, "note": "现场实际签到"},
    ]

    return {
        "crew_teams": teams,
        "crew_commitments": commitments,
        "crew_applications": applications,
        "crew_locks": locks,
        "crew_checkins": checkins,
    }


# 深拷贝，避免运行时修改污染种子常量。
CREW_COLLECTIONS: dict[str, list[dict[str, Any]]] = deepcopy(_seed_collections())
