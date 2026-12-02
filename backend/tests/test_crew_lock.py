"""班组可兑现排期锁定的验收测试：把需求叙述拆成可重复执行的断言。

运行：cd backend && .venv/bin/python -m pytest tests/test_crew_lock.py
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.store import Store


@pytest.fixture()
def client() -> TestClient:
    with TestClient(app) as c:
        c.post("/api/crew-lock/reset")
        yield c


def post(c: TestClient, path: str, body: dict | None = None):
    r = c.post(path, json=body or {})
    assert r.status_code == 200, (path, r.status_code, r.text)
    return r.json()


def test_seed_scenario_matches_narrative(client: TestClient) -> None:
    state = client.get("/api/crew-lock/state").json()
    assert state["ok"] is True
    team = state["teams"][0]
    assert team["code"] == "CREW-HJ-01"
    assert team["quoted_headcount"] == 8
    assert team["window_start"] == "2026-12-05 08:00"
    assert set(team["qualifications"]) == {"高空作业证", "低压电工证"}

    c1 = state["commitments"][0]
    assert c1["code"] == "CMT-HJ01-V1" and c1["headcount"] == 8 and c1["status"] == "有效"

    apps = {a["code"]: a for a in state["applications"]}
    assert apps["APP-A"]["status"] == "待回执"
    assert apps["APP-B"]["status"] == "待回执"
    # A/B 时段重叠 10:00-14:00，且都需要 6 人
    assert apps["APP-A"]["window_start"] == "2026-12-05 08:00"
    assert apps["APP-A"]["window_end"] == "2026-12-05 14:00"
    assert apps["APP-B"]["window_start"] == "2026-12-05 10:00"
    assert apps["APP-B"]["window_end"] == "2026-12-05 16:00"

    rec = state["reconciliation"]
    assert rec["current_commitment"]["headcount"] == 8
    assert rec["triple_consistency"]["all_locks_consistent"] is True
    # 已开工的 APP-C 保留 W01/W02/W03 实际签到
    c1_usage = [c for c in rec["old_commitments"]]  # C1 此时仍有效，不在旧承诺列表
    assert c1_usage == []


def test_full_narrative_correction_then_b_confirm_a_reschedule(client: TestClient) -> None:
    # 1) A 的确认尚无回执时，供应商把 8 人更正为 6 人
    r = post(client, "/api/crew-lock/commitments/1/correct",
             {"headcount": 6, "reason": "供应商核实实际能到场6人"})
    assert r["ok"] is True
    c1, c2 = r["old_commitment"], r["commitment"]
    assert c1["status"] == "已更正" and c1["headcount"] == 8
    assert c2["status"] == "有效" and c2["headcount"] == 6 and c2["version"] == 2

    # 2) 继续确认 B -> 成功，拿到可施工回执与 6 人锁定
    r = post(client, "/api/crew-lock/applications/APP-B/confirm")
    assert r["ok"] is True, r
    assert r["receipt"]["no"].startswith("SG-APP-B-")
    assert r["lock"]["headcount"] == 6
    assert r["lock"]["commitment_id"] == c2["id"]
    assert r["lock"]["commitment_triple"]["commitment_code"] == "CMT-HJ01-V2"

    # 3) 确认 A -> 重叠产能不足，A 转为不足改排且没有回执
    r = post(client, "/api/crew-lock/applications/APP-A/confirm")
    assert r["ok"] is False
    assert r["application"]["status"] == "不足改排"
    assert r["application"]["receipt"] is None
    assert "重叠时段已锁定 6 人" in r["message"]

    # 4) 对账核对点：谁能开工、哪笔还可改排、旧承诺里实际用了谁
    rec = client.get("/api/crew-lock/reconciliation").json()
    can = {item["code"] for item in rec["can_start"]}
    resch = {item["code"]: item for item in rec["reschedulable"]}
    assert "APP-B" in can and "APP-A" not in can
    assert set(resch) == {"APP-A"}
    assert resch["APP-A"]["shortage_reasons"]
    old_c1 = next(c for c in rec["old_commitments"] if c["code"] == "CMT-HJ01-V1")
    assert {u["member_id"] for u in old_c1["actual_users"]} == {"W01", "W02", "W03"}
    remaining = {s["application_code"]: s for s in rec["remaining_slots"]}
    assert remaining["APP-B"]["remaining"] == 0

    # 5) 恢复原申请 -> 原窗口保留
    r = post(client, "/api/crew-lock/applications/APP-A/restore")
    assert r["ok"] is True
    assert r["application"]["status"] == "待回执"
    assert r["application"]["original_window"] == {"start": "2026-12-05 08:00", "end": "2026-12-05 14:00"}

    # 6) 安排不重叠的新窗口（16:00-18:00 与 B 的 10:00-16:00 端点相接）-> 成功
    r = post(client, "/api/crew-lock/applications/APP-A/reschedule",
             {"window_start": "2026-12-05 16:00", "window_end": "2026-12-05 18:00",
              "reason": "避开与B的重叠时段"})
    assert r["ok"] is True, r
    assert r["receipt"] is not None
    rec = client.get("/api/crew-lock/reconciliation").json()
    assert {"APP-A", "APP-B"} <= {item["code"] for item in rec["can_start"]}
    locks = client.get("/api/crew-lock/locks").json()["items"]
    a_lock = next(l for l in locks if l["application_code"] == "APP-A" and l["status"] == "生效")
    b_lock = next(l for l in locks if l["application_code"] == "APP-B" and l["status"] == "生效")
    assert a_lock["window_start"] == "2026-12-05 16:00"
    assert b_lock["window_end"] == "2026-12-05 16:00"  # 端点相接不重叠


def test_attendance_keeps_started_signins_and_replacement_rules(client: TestClient) -> None:
    # APP-C 已在旧承诺 C1 下开工：W01/W02/W03 签到，工位4（W04）空缺
    r = post(client, "/api/crew-lock/applications/APP-C/resign", {"member_id": "W01"})
    assert r["ok"] is True and r["occupancy"]["filled_slots"] == 3

    # 重复回签不再占人力：工位占用不变
    r2 = post(client, "/api/crew-lock/applications/APP-C/resign", {"member_id": "W01"})
    assert r2["ok"] is True and r2["occupancy"]["filled_slots"] == 3

    # 替班只补尚未施工的 W04 工位 -> W09，占用仍是 4 个工位
    r = post(client, "/api/crew-lock/applications/APP-C/substitute", {
        "target_member_id": "W04",
        "substitute": {"member_id": "W09", "name": "赵替班",
                       "qualifications": ["高空作业证", "低压电工证"]},
    })
    assert r["ok"] is True, r
    assert r["occupancy"]["filled_slots"] == 4
    assert r["checkin"]["kind"] == "替班" and r["checkin"]["member_id"] == "W09"

    # 已开工的 W01 不能被替班，实际签到保留
    r = post(client, "/api/crew-lock/applications/APP-C/substitute", {
        "target_member_id": "W01",
        "substitute": {"member_id": "W10", "name": "钱二",
                       "qualifications": ["高空作业证", "低压电工证"]},
    })
    assert r["ok"] is False and "已实际签到" in r["message"]

    # 同一人重复签到幂等
    r = post(client, "/api/crew-lock/applications/APP-C/checkin", {"member_id": "W02"})
    assert r["ok"] is True and r.get("duplicate") is True

    # 工位全部满员后，重复回签仍只留痕、不占新人力（回归：曾错误要求空位）
    r = post(client, "/api/crew-lock/applications/APP-C/resign", {"member_id": "W01"})
    assert r["ok"] is True and r["checkin"]["kind"] == "回签"
    assert r["occupancy"]["filled_slots"] == 4
    r = post(client, "/api/crew-lock/applications/APP-C/resign", {"member_id": "W09"})
    assert r["ok"] is True and r["occupancy"]["filled_slots"] == 4

    # 更正后旧承诺实际使用名单包含替班 W09
    post(client, "/api/crew-lock/commitments/1/correct", {"headcount": 6})
    rec = client.get("/api/crew-lock/reconciliation").json()
    old_c1 = next(c for c in rec["old_commitments"] if c["code"] == "CMT-HJ01-V1")
    used = {(u["member_id"], u["via"]) for u in old_c1["actual_users"]}
    assert ("W01", "签到") in used and ("W09", "替班") in used
    assert ("W10", "替班") not in used  # 被拒绝的替班没有计入


def test_overlap_capacity_and_non_overlap_reuse(client: TestClient) -> None:
    # 新班组承诺 2 人，两个完全重叠的申请各需 2 人：第二个必须被拦
    post(client, "/api/crew-lock/teams", {
        "code": "CREW-T2", "name": "测试二班", "vendor_name": "测试供应商",
        "quoted_headcount": 2, "window_start": "2026-12-10 08:00", "window_end": "2026-12-10 20:00",
        "qualifications": ["高空作业证"],
        "members": [{"member_id": "T1", "name": "甲", "qualifications": ["高空作业证"]},
                    {"member_id": "T2", "name": "乙", "qualifications": ["高空作业证"]}],
    })
    post(client, "/api/crew-lock/commitments", {"team_id": 2, "headcount": 2})
    post(client, "/api/crew-lock/applications", {
        "code": "T-A", "name": "重叠任务甲", "team_id": 2,
        "window_start": "2026-12-10 09:00", "window_end": "2026-12-10 12:00",
        "required_headcount": 2, "required_qualifications": ["高空作业证"],
    })
    post(client, "/api/crew-lock/applications", {
        "code": "T-B", "name": "重叠任务乙", "team_id": 2,
        "window_start": "2026-12-10 10:00", "window_end": "2026-12-10 13:00",
        "required_headcount": 2, "required_qualifications": ["高空作业证"],
    })
    r = post(client, "/api/crew-lock/applications/T-A/confirm")
    assert r["ok"] is True
    r = post(client, "/api/crew-lock/applications/T-B/confirm")
    assert r["ok"] is False and "重叠时段已锁定 2 人" in r["message"]

    # 不重叠窗口（13:00 起，端点相接）仍可使用同一班组同一批人
    r = post(client, "/api/crew-lock/applications/T-B/reschedule",
             {"window_start": "2026-12-10 13:00", "window_end": "2026-12-10 17:00"})
    assert r["ok"] is True, r


def test_duplicate_confirm_is_idempotent(client: TestClient) -> None:
    r1 = post(client, "/api/crew-lock/applications/APP-B/confirm")
    assert r1["ok"] is True
    lock_count = len(client.get("/api/crew-lock/locks").json()["items"])
    r2 = post(client, "/api/crew-lock/applications/APP-B/confirm")
    assert r2["ok"] is True and r2.get("already_confirmed") is True
    assert len(client.get("/api/crew-lock/locks").json()["items"]) == lock_count


def test_generic_module_actions_drive_crew_domain(client: TestClient) -> None:
    # 供应商报价入口（通用 actions，带 values）：8 -> 6
    r = client.post("/api/vendor_quote/4/actions",
                    json={"action": "更正人力承诺", "values": {"headcount": 6}}).json()
    assert r["ok"] is True
    assert r["data"]["crew"]["commitment"]["headcount"] == 6

    # 排期统筹入口（通用 actions，无 values，靠种子行的 crew_application_code 关联）
    r = client.post("/api/rehearsal_schedule/5/actions", json={"action": "确认排期"}).json()
    assert r["ok"] is True and r["entry"]["status"] == "已确认"
    assert r["entry"]["crew_receipt_no"].startswith("SG-APP-B-")

    r = client.post("/api/rehearsal_schedule/4/actions", json={"action": "确认排期"}).json()
    assert r["ok"] is False
    assert r["data"]["crew"]["application"]["code"] == "APP-A"

    # 恢复原申请通用动作
    r = client.post("/api/rehearsal_schedule/4/actions", json={"action": "恢复原申请"}).json()
    assert r["ok"] is True and r["entry"]["status"] == "待确认"


def test_persistence_visible_to_new_store_instance(client: TestClient) -> None:
    post(client, "/api/crew-lock/commitments/1/correct", {"headcount": 6})
    post(client, "/api/crew-lock/applications/APP-B/confirm")
    # 另起一个 Store 实例（模拟刷新/重启后的新进程读取同一 sqlite）
    other = Store()
    commitments = other.rows("crew_commitments")
    assert any(c["code"] == "CMT-HJ01-V2" and c["headcount"] == 6 and c["status"] == "有效"
               for c in commitments)
    apps = other.rows("crew_applications")
    b = next(a for a in apps if a["code"] == "APP-B")
    assert b["status"] == "可施工" and b["receipt"]["no"].startswith("SG-APP-B-")
