#!/usr/bin/env python3
"""班组可兑现排期锁定 · 端到端叙事验收脚本（仅用标准库）。

用法：
    cd backend
    ./run.sh                      # 另开终端启动服务
    .venv/bin/python scripts/crew_scenario_http.py http://127.0.0.1:8000

脚本会先调用 /api/crew-lock/reset 恢复内置 A/B 场景，然后按需求叙述顺序：
  1. 两个布置任务 A/B 同时提交、均在等可施工回执；
  2. A 的确认尚无回执时，供应商把 8 人更正为 6 人；
  3. 旧承诺下已开工班组的实际签到保留，验证重复回签幂等与替班规则；
  4. 继续确认 B（成功开工），确认 A（重叠产能不足 -> 不足改排）；
  5. 对账核对：谁能开工、哪笔还可改排、旧承诺里实际用了谁、剩余名额；
  6. 恢复 A 原申请并安排不重叠新窗口，A 取得回执。
任何断言失败都会以非零码退出。
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from typing import Any

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
failures: list[str] = []
steps = 0


def call(method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    data = json.dumps(body or {}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        f"{BASE}{path}", data=data, method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        raise AssertionError(f"{method} {path} -> HTTP {exc.code}: {detail}") from exc


def check(name: str, condition: bool, detail: str = "") -> None:
    global steps
    steps += 1
    mark = "PASS" if condition else "FAIL"
    print(f"[{mark}] {name}" + (f" — {detail}" if detail and not condition else ""))
    if not condition:
        failures.append(f"{name}: {detail}")


def main() -> int:
    print(f"目标服务：{BASE}")
    health = call("GET", "/api/health")
    check("健康检查", health.get("ok") is True, str(health))

    call("POST", "/api/crew-lock/reset")
    state = call("GET", "/api/crew-lock/state")
    apps = {a["code"]: a for a in state["applications"]}
    c1 = next(c for c in state["commitments"] if c["code"] == "CMT-HJ01-V1")
    check("初始旧承诺 C1 报价/承诺 8 人且有效",
          c1["headcount"] == 8 and c1["status"] == "有效")
    check("A/B 两份申请都在等可施工回执",
          apps["APP-A"]["status"] == "待回执" and apps["APP-B"]["status"] == "待回执")
    check("A/B 时段重叠且各需 6 人",
          apps["APP-A"]["window_start"] == "2026-12-05 08:00"
          and apps["APP-A"]["window_end"] == "2026-12-05 14:00"
          and apps["APP-B"]["window_start"] == "2026-12-05 10:00"
          and apps["APP-B"]["window_end"] == "2026-12-05 16:00"
          and apps["APP-A"]["required_headcount"] == 6
          and apps["APP-B"]["required_headcount"] == 6)

    # --- 签到/替班/回签规则（旧承诺 C1 下已开工的 APP-C）---
    r = call("POST", "/api/crew-lock/applications/APP-C/resign", {"member_id": "W01"})
    occ1 = r["occupancy"]
    r = call("POST", "/api/crew-lock/applications/APP-C/resign", {"member_id": "W01"})
    occ2 = r["occupancy"]
    check("重复回签不新增人力占用", occ1 == occ2 and occ2["filled_slots"] == 3, str(occ2))

    r = call("POST", "/api/crew-lock/applications/APP-C/substitute", {
        "target_member_id": "W04",
        "substitute": {"member_id": "W09", "name": "赵替班",
                       "qualifications": ["高空作业证", "低压电工证"]},
        "reason": "W04 尚未施工，安排替班",
    })
    check("替班只补尚未施工的 W04 空位且名额不增加",
          r["ok"] and r["occupancy"]["filled_slots"] == 4 and r["checkin"]["member_id"] == "W09",
          r.get("message", ""))

    r = call("POST", "/api/crew-lock/applications/APP-C/substitute", {
        "target_member_id": "W01",
        "substitute": {"member_id": "W10", "name": "钱二",
                       "qualifications": ["高空作业证", "低压电工证"]},
    })
    check("已开工的 W01 拒绝替班并保留实际签到",
          (not r["ok"]) and "已实际签到" in r["message"], r.get("message", ""))

    # --- 高潮：A 尚无回执时录入缩减人力 8 -> 6 ---
    r = call("POST", "/api/crew-lock/commitments/1/correct",
             {"headcount": 6, "reason": "供应商更正：实际能到场6人"})
    check("更正成功：C1(8) 已更正保留，C2(6) 为唯一有效承诺",
          r["ok"] and r["old_commitment"]["status"] == "已更正"
          and r["old_commitment"]["headcount"] == 8
          and r["commitment"]["status"] == "有效" and r["commitment"]["headcount"] == 6
          and r["commitment"]["version"] == 2, r.get("message", ""))

    # --- 继续确认 B ---
    r = call("POST", "/api/crew-lock/applications/APP-B/confirm", {})
    check("B 确认通过并取得可施工回执",
          r["ok"] and r["receipt"]["no"].startswith("SG-APP-B-")
          and r["lock"]["headcount"] == 6
          and r["lock"]["commitment_triple"]["commitment_code"] == "CMT-HJ01-V2",
          r.get("message", ""))

    # --- 确认 A：重叠产能不足 ---
    r = call("POST", "/api/crew-lock/applications/APP-A/confirm", {})
    check("A 因重叠时段产能不足被拦、无回执、保留原申请为不足改排",
          (not r["ok"]) and r["application"]["status"] == "不足改排"
          and r["application"]["receipt"] is None
          and "重叠时段已锁定 6 人" in r["message"], r.get("message", ""))

    # --- 对账核对点 ---
    rec = call("GET", "/api/crew-lock/reconciliation")
    can = {item["code"] for item in rec["can_start"]}
    resch = {item["code"] for item in rec["reschedulable"]}
    check("核对谁能开工：B 可开工（C 为已开工历史任务）", "APP-B" in can and "APP-A" not in can, str(can))
    check("核对哪笔还可改排：仅 A", resch == {"APP-A"}, str(resch))
    old_c1 = next(c for c in rec["old_commitments"] if c["code"] == "CMT-HJ01-V1")
    users = {(u["member_id"], u["via"]) for u in old_c1["actual_users"]}
    check("旧承诺 C1 实际用了谁：W01/W02/W03 签到 + W09 替班",
          {("W01", "签到"), ("W02", "签到"), ("W03", "签到"), ("W09", "替班")} <= users, str(users))
    remaining = {s["application_code"]: s for s in rec["remaining_slots"]}
    check("剩余名额对得上：B 窗口 6-6=0", remaining["APP-B"]["remaining"] == 0, str(remaining["APP-B"]))
    check("人数/时段/资质同出一项有效承诺：全部锁定一致",
          rec["triple_consistency"]["all_locks_consistent"] is True)

    # --- 恢复原申请 + 新窗口改排 ---
    r = call("POST", "/api/crew-lock/applications/APP-A/restore")
    check("恢复 A 原申请并保留原窗口",
          r["ok"] and r["application"]["status"] == "待回执"
          and r["application"]["original_window"]["start"] == "2026-12-05 08:00")
    r = call("POST", "/api/crew-lock/applications/APP-A/reschedule",
             {"window_start": "2026-12-05 16:00", "window_end": "2026-12-05 18:00",
              "reason": "安排不重叠新施工窗口"})
    check("A 改排到 16:00-18:00（与 B 端点相接不重叠）并取得回执",
          r["ok"] and r["receipt"] is not None, r.get("message", ""))

    rec = call("GET", "/api/crew-lock/reconciliation")
    can = {item["code"] for item in rec["can_start"]}
    check("最终 A/B 均持回执可开工", {"APP-A", "APP-B"} <= can, str(can))

    print(f"\n共执行 {steps} 项核对，失败 {len(failures)} 项。")
    if failures:
        print("失败明细：")
        for item in failures:
            print(" -", item)
        return 1
    print("✅ 端到端叙事验收全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
