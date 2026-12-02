"""班组可兑现排期锁定领域服务。

聚合根是“班组（报价快照）→ 人力承诺版本 → 布置申请 → 排期锁定/回执 → 签到台账”。
所有写操作在 store.edit_many 的单 SQLite 事务内完成，保证两个入口读到的
承诺人数、资质、剩余名额来自同一份持久化数据。
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from typing import Any

from app.crew.rules import (
    CrewRuleError,
    evaluate_capacity,
    norm_dt,
    parse_dt,
    qualification_coverage,
    window_contains,
)
from app.crew.seed_data import CREW_COLLECTIONS
from app.store import store

COLLECTION_KEYS = [
    "crew_teams",
    "crew_commitments",
    "crew_applications",
    "crew_locks",
    "crew_checkins",
]

APP_WAIT = "待回执"
APP_READY = "可施工"
APP_SHORT = "不足改排"
APP_RESCHEDULED = "已改排"
APP_STARTED = "已开工"
APP_WITHDRAWN = "已撤回"

CMT_VALID = "有效"
CMT_SUPERSEDED = "已更正"
CMT_WITHDRAWN = "已撤回"

LOCK_ACTIVE = "生效"
LOCK_RELEASED = "已释放"


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def event(action: str, detail: str, at: str | None = None) -> dict[str, str]:
    return {"at": at or now_text(), "action": action, "detail": detail}


class CrewLockService:
    # ---------- 读取与对账 ----------

    def _collections(self) -> dict[str, list[dict[str, Any]]]:
        return {key: store.rows(key) for key in COLLECTION_KEYS}

    def state(self) -> dict[str, Any]:
        data = self._collections()
        return {
            "ok": True,
            "generated_at": now_text(),
            "teams": data["crew_teams"],
            "commitments": data["crew_commitments"],
            "applications": data["crew_applications"],
            "locks": data["crew_locks"],
            "checkins": data["crew_checkins"],
            "reconciliation": self.reconciliation(),
        }

    def list_teams(self) -> list[dict[str, Any]]:
        return store.rows("crew_teams")

    def list_commitments(self, team_id: int | None = None, status: str | None = None) -> list[dict[str, Any]]:
        rows = store.rows("crew_commitments")
        if team_id is not None:
            rows = [row for row in rows if row.get("team_id") == int(team_id)]
        if status:
            rows = [row for row in rows if row.get("status") == status]
        return rows

    def list_applications(self, team_id: int | None = None, status: str | None = None) -> list[dict[str, Any]]:
        rows = store.rows("crew_applications")
        if team_id is not None:
            rows = [row for row in rows if row.get("team_id") == int(team_id)]
        if status:
            rows = [row for row in rows if row.get("status") == status]
        return rows

    def list_locks(self) -> list[dict[str, Any]]:
        return store.rows("crew_locks")

    def list_checkins(self, application_id: int | None = None) -> list[dict[str, Any]]:
        rows = store.rows("crew_checkins")
        if application_id is not None:
            rows = [row for row in rows if row.get("application_id") == int(application_id)]
        return rows

    def get_application(self, aid: Any) -> dict[str, Any] | None:
        return self._find_application(self._collections(), aid)

    @staticmethod
    def _find_application(c: dict[str, list[dict[str, Any]]], key: Any) -> dict[str, Any] | None:
        if key is None:
            return None
        text = str(key).strip()
        try:
            key_id = int(text)
        except (TypeError, ValueError):
            key_id = None
        for app in c["crew_applications"]:
            if key_id is not None and app.get("id") == key_id:
                return app
            if app.get("code") == text:
                return app
        return None

    def team_by_quote(self, quote_id: Any) -> dict[str, Any] | None:
        try:
            quote_id_int = int(quote_id)
        except (TypeError, ValueError):
            quote_id_int = None
        for team in store.rows("crew_teams"):
            if quote_id_int is not None and team.get("quote_id") == quote_id_int:
                return team
        return None

    def application_by_schedule_entry(self, entry_id: Any) -> dict[str, Any] | None:
        try:
            entry_id_int = int(entry_id)
        except (TypeError, ValueError):
            entry_id_int = None
        for app in store.rows("crew_applications"):
            if app.get("schedule_entry_id") == entry_id_int:
                return app
        return None

    def current_commitment(self, team_id: int) -> dict[str, Any] | None:
        valid = [
            row for row in store.rows("crew_commitments")
            if row.get("team_id") == int(team_id) and row.get("status") == CMT_VALID
        ]
        return max(valid, key=lambda row: int(row.get("id", 0)), default=None)

    def reconciliation(self, team_id: int | None = None) -> dict[str, Any]:
        """回答场景核对三问：谁能开工、哪笔还可改排、旧承诺里实际用了谁。"""
        c = self._collections()
        teams = c["crew_teams"]
        team = next((t for t in teams if team_id is not None and t["id"] == int(team_id)), None)
        if team is None:
            team = teams[0] if teams else None
        if team is None:
            return {"ok": True, "teams": [], "can_start": [], "reschedulable": [], "old_commitments": []}

        tid = team["id"]
        quote_row = next(
            (q for q in store.rows("vendor_quote") if q.get("id") == team.get("quote_id")),
            None,
        )
        commitments = sorted(
            (cmt for cmt in c["crew_commitments"] if cmt.get("team_id") == tid),
            key=lambda row: int(row["id"]),
        )
        current = next((cmt for cmt in reversed(commitments) if cmt.get("status") == CMT_VALID), None)
        apps = [app for app in c["crew_applications"] if app.get("team_id") == tid]

        entry_views: list[dict[str, Any]] = []
        for app in apps:
            own_lock = next(
                (lock for lock in c["crew_locks"] if lock.get("id") == app.get("lock_id")),
                None,
            ) or next(
                (lock for lock in c["crew_locks"]
                 if lock.get("application_id") == app["id"] and lock.get("status") == LOCK_ACTIVE),
                None,
            )
            cap_now = evaluate_capacity(
                current, c["crew_locks"],
                app["window_start"], app["window_end"],
                int(app["required_headcount"]),
            ) if current else None
            fresh_check = evaluate_capacity(
                current, c["crew_locks"],
                app["window_start"], app["window_end"],
                int(app["required_headcount"]),
                exclude_application_id=app["id"],
            ) if current else None
            can_start = app.get("status") in (APP_READY, APP_STARTED) and bool(app.get("receipt"))
            reschedulable = app.get("status") in (APP_WAIT, APP_SHORT)
            entry_views.append({
                "application_id": app["id"],
                "code": app["code"],
                "name": app["name"],
                "status": app["status"],
                "window_start": app["window_start"],
                "window_end": app["window_end"],
                "required_headcount": app["required_headcount"],
                "commitment_code": (current or {}).get("code") if app.get("commitment_id") == (current or {}).get("id") else None,
                "bound_commitment_id": app.get("commitment_id"),
                "receipt_no": (app.get("receipt") or {}).get("no"),
                "can_start": can_start,
                "reschedulable": reschedulable,
                "capacity_now": cap_now,
                "fresh_confirm_sufficient": (fresh_check or {}).get("sufficient"),
                "own_lock_code": (own_lock or {}).get("code"),
                "occupancy": self._occupancy(own_lock),
            })

        can_start = [
            {"code": view["code"], "name": view["name"], "receipt_no": view["receipt_no"],
             "window_start": view["window_start"], "window_end": view["window_end"]}
            for view in entry_views if view["can_start"]
        ]
        reschedulable = []
        for view in entry_views:
            if not view["reschedulable"]:
                continue
            app_row = next((a for a in apps if a["code"] == view["code"]), None)
            check = (app_row or {}).get("last_check") or {}
            reasons = check.get("reasons", []) if not check.get("ok", False) else []
            if not reasons and view.get("fresh_confirm_sufficient") is False and (cap := view.get("capacity_now")):
                reasons = cap.get("reasons", [])
            reschedulable.append({
                "code": view["code"], "name": view["name"], "status": view["status"],
                "window_start": view["window_start"], "window_end": view["window_end"],
                "shortage_reasons": reasons,
            })

        old_commitments = []
        for cmt in commitments:
            if cmt.get("status") == CMT_VALID:
                continue
            cks = [
                ck for ck in c["crew_checkins"]
                if ck.get("commitment_id") == cmt["id"] and ck.get("kind") in ("签到", "替班")
            ]
            users: list[dict[str, Any]] = []
            seen: set[str] = set()
            for ck in sorted(cks, key=lambda row: str(row.get("at", ""))):
                mid = str(ck.get("member_id"))
                if mid in seen:
                    continue
                seen.add(mid)
                app_row = next((a for a in apps if a["id"] == ck.get("application_id")), None)
                users.append({
                    "member_id": ck.get("member_id"),
                    "name": ck.get("member_name"),
                    "via": ck.get("kind"),
                    "application_code": (app_row or {}).get("code"),
                    "application_name": (app_row or {}).get("name"),
                    "at": ck.get("at"),
                })
            cmt_locks = [lock for lock in c["crew_locks"] if lock.get("commitment_id") == cmt["id"]]
            old_commitments.append({
                "commitment_id": cmt["id"],
                "code": cmt["code"],
                "version": cmt.get("version"),
                "headcount": cmt.get("headcount"),
                "status": cmt.get("status"),
                "reason": cmt.get("reason"),
                "created_at": cmt.get("created_at"),
                "locks": [
                    {"code": lock.get("code"), "application_code": lock.get("application_code"),
                     "headcount": lock.get("headcount"), "window_start": lock.get("window_start"),
                     "window_end": lock.get("window_end"), "status": lock.get("status")}
                    for lock in cmt_locks
                ],
                "actual_users": users,
                "used_member_count": len(users),
                "checkin_records": len(cks),
            })

        remaining_slots = []
        if current:
            for view in entry_views:
                cap = view["capacity_now"] or {}
                remaining_slots.append({
                    "application_code": view["code"],
                    "window_start": view["window_start"],
                    "window_end": view["window_end"],
                    "commitment_code": current["code"],
                    "capacity": current["headcount"],
                    "overlap_locked": cap.get("overlap_used", 0),
                    "remaining": cap.get("remaining", 0),
                })

        triple_consistency = self._triple_consistency(
            team, quote_row, current, c["crew_locks"], commitments
        )

        return {
            "ok": True,
            "team": team,
            "quote": quote_row,
            "current_commitment": current,
            "triple_consistency": triple_consistency,
            "entries": entry_views,
            "can_start": can_start,
            "reschedulable": reschedulable,
            "old_commitments": old_commitments,
            "remaining_slots": remaining_slots,
        }

    @staticmethod
    def _occupancy(lock: dict[str, Any] | None) -> dict[str, int]:
        if not lock:
            return {"locked_slots": 0, "filled_slots": 0, "vacant_slots": 0}
        slots = lock.get("slots") or []
        filled = sum(1 for slot in slots if slot.get("actual_member_id"))
        return {
            "locked_slots": int(lock.get("headcount") or len(slots)),
            "filled_slots": filled,
            "vacant_slots": max(0, int(lock.get("headcount") or len(slots)) - filled),
        }

    @staticmethod
    def _triple_consistency(
        team: dict[str, Any], quote: dict[str, Any] | None,
        current: dict[str, Any] | None, locks: list[dict[str, Any]],
        commitments: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """核对每条锁定采用的人数/时段/资质是否全部出自同一项有效承诺。"""
        cmt_by_id = {cmt["id"]: cmt for cmt in commitments}
        lock_checks = []
        for lock in locks:
            triple = lock.get("commitment_triple") or {}
            bound = cmt_by_id.get(lock.get("commitment_id"))
            consistent = bool(
                bound
                and triple.get("commitment_code") == bound.get("code")
                and int(triple.get("commitment_headcount") or 0) == int(bound.get("headcount") or 0)
                and triple.get("window_start") == bound.get("window_start")
                and triple.get("window_end") == bound.get("window_end")
                and list(triple.get("qualifications") or []) == list(bound.get("qualifications") or [])
            )
            lock_checks.append({
                "lock_code": lock.get("code"),
                "application_code": lock.get("application_code"),
                "commitment_id": lock.get("commitment_id"),
                "commitment_code": triple.get("commitment_code"),
                "bound_commitment_status": (bound or {}).get("status"),
                "triple_consistent": consistent,
                "adopted": {
                    "headcount": triple.get("commitment_headcount"),
                    "window_start": triple.get("window_start"),
                    "window_end": triple.get("window_end"),
                    "qualifications": triple.get("qualifications"),
                },
            })
        return {
            "quote_no": (quote or {}).get("登记编号") or team.get("quote_no"),
            "quote_quoted_headcount": team.get("quoted_headcount"),
            "quote_window": [team.get("window_start"), team.get("window_end")],
            "quote_qualifications": team.get("qualifications"),
            "current_commitment_code": (current or {}).get("code"),
            "current_commitment_headcount": (current or {}).get("headcount"),
            "current_window": [(current or {}).get("window_start"), (current or {}).get("window_end")],
            "current_qualifications": (current or {}).get("qualifications"),
            "rule": "排期采用的班组人数、服务时段、现场资质必须出自同一项有效承诺。",
            "locks": lock_checks,
            "all_locks_consistent": all(item["triple_consistent"] for item in lock_checks) if lock_checks else True,
        }

    # ---------- 班组与承诺写入 ----------

    def register_team(self, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            with store.edit_many(COLLECTION_KEYS) as c:
                return self._register_team(c, payload)
        except CrewRuleError as exc:
            return {"ok": False, "message": str(exc)}

    def _register_team(self, c: dict[str, list[dict[str, Any]]], payload: dict[str, Any]) -> dict[str, Any]:
        name = str(payload.get("name") or "").strip()
        if not name:
            return {"ok": False, "message": "缺少班组名称"}
        try:
            headcount = int(payload.get("quoted_headcount"))
            if headcount <= 0:
                raise CrewRuleError("报价班组人数必须大于 0")
            ws = norm_dt(payload.get("window_start"))
            we = norm_dt(payload.get("window_end"))
            if parse_dt(we) <= parse_dt(ws):
                raise CrewRuleError("服务时段结束时间必须晚于开始时间")
        except (TypeError, ValueError, CrewRuleError) as exc:
            return {"ok": False, "message": f"班组报价信息无效：{exc}"}
        code = str(payload.get("code") or "").strip()
        next_id = max((row["id"] for row in c["crew_teams"]), default=0) + 1
        code = code or f"CREW-{next_id:04d}"
        if any(t.get("code") == code for t in c["crew_teams"]):
            return {"ok": False, "message": f"班组编号 {code} 已存在"}
        members = self._normalize_members(payload.get("members"))
        team = {
            "id": next_id,
            "code": code,
            "name": name,
            "vendor_name": str(payload.get("vendor_name") or "").strip(),
            "quote_module": "vendor_quote",
            "quote_id": payload.get("quote_id"),
            "quote_no": str(payload.get("quote_no") or "").strip(),
            "quoted_headcount": headcount,
            "window_start": ws,
            "window_end": we,
            "qualifications": [str(x).strip() for x in (payload.get("qualifications") or []) if str(x).strip()],
            "members": members,
            "created_at": now_text(),
            "remark": str(payload.get("remark") or "").strip(),
        }
        c["crew_teams"].append(team)
        return {"ok": True, "message": f"班组 {name} 已登记，报价班组人数 {headcount} 人", "team": team}

    def create_commitment(self, team_id: Any, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            with store.edit_many(COLLECTION_KEYS) as c:
                team = self._team_by_id(c, team_id)
                if team is None:
                    return {"ok": False, "message": f"班组 {team_id} 不存在"}
                return self._create_commitment(c, team, payload)
        except CrewRuleError as exc:
            return {"ok": False, "message": str(exc)}

    def correct_commitment(self, cid: Any, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            with store.edit_many(COLLECTION_KEYS) as c:
                cmt = self._commitment_by_key(c, cid)
                if cmt is None:
                    return {"ok": False, "message": f"人力承诺 {cid} 不存在"}
                if cmt.get("status") != CMT_VALID:
                    return {
                        "ok": False,
                        "message": f"承诺 {cmt['code']} 当前状态为「{cmt['status']}」，只能更正有效承诺",
                        "commitment": cmt,
                    }
                team = self._team_by_id(c, cmt["team_id"])
                payload = dict(payload or {})
                payload.setdefault("reason", f"供应商更正到场人力（{cmt['headcount']}人→{payload.get('headcount')}人）")
                result = self._create_commitment(c, team, payload, base=cmt)
                if result.get("ok"):
                    result["old_commitment"] = cmt
                    result["message"] = (
                        f"已把 {cmt['code']} 的 {cmt['headcount']} 人更正为 "
                        f"{result['commitment']['headcount']} 人：旧承诺置为「已更正」并完整保留"
                        f"实际签到与使用记录，新承诺 {result['commitment']['code']} 成为唯一有效承诺。"
                    )
                return result
        except CrewRuleError as exc:
            return {"ok": False, "message": str(exc)}

    def withdraw_commitment(self, cid: Any) -> dict[str, Any]:
        with store.edit_many(COLLECTION_KEYS) as c:
            cmt = self._commitment_by_key(c, cid)
            if cmt is None:
                return {"ok": False, "message": f"人力承诺 {cid} 不存在"}
            active_locks = [
                lock for lock in c["crew_locks"]
                if lock.get("commitment_id") == cmt["id"] and lock.get("status") == LOCK_ACTIVE
            ]
            if active_locks:
                return {"ok": False, "message": f"承诺 {cmt['code']} 下仍有 {len(active_locks)} 笔生效锁定，不能撤回"}
            cmt["status"] = CMT_WITHDRAWN
            return {"ok": True, "message": f"承诺 {cmt['code']} 已撤回", "commitment": cmt}

    def _create_commitment(
        self,
        c: dict[str, list[dict[str, Any]]],
        team: dict[str, Any],
        payload: dict[str, Any],
        *,
        base: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            headcount = int(payload.get("headcount"))
            if headcount <= 0:
                raise CrewRuleError("能到场人数必须大于 0")
        except (TypeError, ValueError):
            return {"ok": False, "message": "缺少有效的能到场人数 headcount"}

        try:
            ws = norm_dt(payload["window_start"]) if payload.get("window_start") else team["window_start"]
            we = norm_dt(payload["window_end"]) if payload.get("window_end") else team["window_end"]
            if parse_dt(we) <= parse_dt(ws):
                raise CrewRuleError("承诺服务时段结束时间必须晚于开始时间")
        except CrewRuleError as exc:
            return {"ok": False, "message": str(exc)}

        qualifications = [str(x).strip() for x in (payload.get("qualifications") or team.get("qualifications") or []) if str(x).strip()]
        members = self._resolve_members(c, team, base, payload)

        if base is None:
            valid = [x for x in c["crew_commitments"] if x.get("team_id") == team["id"] and x.get("status") == CMT_VALID]
            base = max(valid, key=lambda x: int(x["id"]), default=None)

        next_id = max((row["id"] for row in c["crew_commitments"]), default=0) + 1
        version = int(base["version"]) + 1 if base else 1
        prefix = str(team.get("code", f"CREW-{team['id']:04d}")).replace("CREW-", "").replace("-", "")
        code = str(payload.get("code") or f"CMT-{prefix}-V{version}")
        if any(cmt.get("code") == code for cmt in c["crew_commitments"]):
            return {"ok": False, "message": f"承诺编号 {code} 已存在"}

        commitment = {
            "id": next_id,
            "code": code,
            "team_id": team["id"],
            "version": version,
            "quote_ref": {"module": "vendor_quote", "id": team.get("quote_id"), "no": team.get("quote_no")},
            "headcount": headcount,
            "quoted_headcount": team.get("quoted_headcount"),
            "window_start": ws,
            "window_end": we,
            "qualifications": qualifications,
            "member_ids": [m["member_id"] for m in members],
            "members": members,
            "status": CMT_VALID,
            "source": str(payload.get("source") or "供应商确认布场人力承诺").strip(),
            "reason": str(payload.get("reason") or payload.get("note") or "").strip(),
            "created_at": now_text(),
            "based_on": base["id"] if base else None,
            "superseded_by": None,
        }
        c["crew_commitments"].append(commitment)
        if base is not None:
            base["status"] = CMT_SUPERSEDED
            base["superseded_by"] = next_id
        return {
            "ok": True,
            "message": (
                f"已确认承诺 {code}（第{version}版）：{team['name']} 能到场 {headcount} 人，"
                f"服务时段 {ws}~{we}，资质 {'、'.join(qualifications) or '未要求'}；"
                "人数、时段、资质均快照自同一项承诺及其报价来源。"
            ),
            "commitment": commitment,
        }

    @staticmethod
    def _normalize_members(raw: Any) -> list[dict[str, Any]]:
        members: list[dict[str, Any]] = []
        for index, item in enumerate(raw or []):
            if isinstance(item, str):
                members.append({"member_id": f"M{index + 1:02d}", "name": item, "qualifications": []})
            elif isinstance(item, dict) and str(item.get("name") or "").strip():
                members.append({
                    "member_id": str(item.get("member_id") or f"M{index + 1:02d}"),
                    "name": str(item["name"]).strip(),
                    "qualifications": [str(x).strip() for x in (item.get("qualifications") or []) if str(x).strip()],
                })
        return members

    def _resolve_members(
        self,
        c: dict[str, list[dict[str, Any]]],
        team: dict[str, Any],
        base: dict[str, Any] | None,
        payload: dict[str, Any],
    ) -> list[dict[str, Any]]:
        if payload.get("members"):
            return self._normalize_members(payload["members"])
        if payload.get("member_ids"):
            roster = {m["member_id"]: m for m in team.get("members") or []}
            resolved = []
            for mid in payload["member_ids"]:
                if str(mid) not in roster:
                    raise CrewRuleError(f"承诺名单包含班组名册外成员：{mid}")
                resolved.append(deepcopy(roster[str(mid)]))
            return resolved
        if base and base.get("members"):
            members = deepcopy(base["members"])
            return members[: int(payload.get("headcount", len(members)))] if int(payload.get("headcount", len(members))) < len(members) else members
        members = deepcopy(team.get("members") or [])
        headcount = int(payload.get("headcount", len(members)))
        return members[:headcount] if headcount < len(members) else members

    @staticmethod
    def _team_by_id(c: dict[str, list[dict[str, Any]]], key: Any) -> dict[str, Any] | None:
        text = str(key).strip()
        try:
            key_id = int(text)
        except (TypeError, ValueError):
            key_id = None
        for team in c["crew_teams"]:
            if key_id is not None and team["id"] == key_id:
                return team
            if team.get("code") == text:
                return team
        return None

    @staticmethod
    def _commitment_by_key(c: dict[str, list[dict[str, Any]]], key: Any) -> dict[str, Any] | None:
        text = str(key).strip()
        try:
            key_id = int(text)
        except (TypeError, ValueError):
            key_id = None
        for cmt in c["crew_commitments"]:
            if key_id is not None and cmt["id"] == key_id:
                return cmt
            if cmt.get("code") == text:
                return cmt
        return None

    # ---------- 布置申请 ----------

    def submit_application(self, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            with store.edit_many(COLLECTION_KEYS) as c:
                return self._submit_application(c, payload)
        except CrewRuleError as exc:
            return {"ok": False, "message": str(exc)}

    def _submit_application(self, c: dict[str, list[dict[str, Any]]], payload: dict[str, Any]) -> dict[str, Any]:
        team = self._team_by_id(c, payload.get("team_id") or payload.get("team_code"))
        if team is None:
            return {"ok": False, "message": "提交申请必须指定已登记的班组 team_id"}
        name = str(payload.get("name") or "").strip()
        if not name:
            return {"ok": False, "message": "缺少布置任务名称"}
        try:
            ws = norm_dt(payload["window_start"])
            we = norm_dt(payload["window_end"])
            if parse_dt(we) <= parse_dt(ws):
                raise CrewRuleError("施工结束时间必须晚于开始时间")
            required = int(payload.get("required_headcount"))
            if required <= 0:
                raise CrewRuleError("需求人数必须大于 0")
        except (KeyError, TypeError, ValueError, CrewRuleError) as exc:
            return {"ok": False, "message": f"申请时段或人数无效：{exc}"}

        next_id = max((row["id"] for row in c["crew_applications"]), default=0) + 1
        code = str(payload.get("code") or f"APP-{next_id}").strip()
        if any(app.get("code") == code for app in c["crew_applications"]):
            return {"ok": False, "message": f"申请编号 {code} 已存在"}
        quals = [str(x).strip() for x in (payload.get("required_qualifications") or []) if str(x).strip()]
        app = {
            "id": next_id,
            "code": code,
            "name": name,
            "team_id": team["id"],
            "schedule_module": "rehearsal_schedule",
            "schedule_entry_id": payload.get("schedule_entry_id"),
            "quote_id": payload.get("quote_id") or team.get("quote_id"),
            "window_start": ws,
            "window_end": we,
            "required_headcount": required,
            "required_qualifications": quals,
            "status": APP_WAIT,
            "commitment_id": None,
            "lock_id": None,
            "receipt": None,
            "original_window": {"start": ws, "end": we},
            "rescheduled": False,
            "submitted_at": now_text(),
            "confirmed_at": None,
            "last_check": None,
            "note": str(payload.get("note") or "").strip(),
            "events": [event("提交布置申请", "申请已提交，等待可施工回执。")],
        }
        c["crew_applications"].append(app)
        return {
            "ok": True,
            "message": f"布置申请 {code}（{name}）已提交，状态：待回执；等待排期统筹核对布场人力承诺。",
            "application": app,
        }

    def check_application(self, aid: Any, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        c = self._collections()
        app = self._find_application(c, aid)
        if app is None:
            return {"ok": False, "message": f"布置申请 {aid} 不存在"}
        result = self._evaluate(c, app, (payload or {}).get("commitment_id"))
        result["application"] = app
        return result

    def confirm_application(self, aid: Any, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            with store.edit_many(COLLECTION_KEYS) as c:
                app = self._find_application(c, aid)
                if app is None:
                    return {"ok": False, "message": f"布置申请 {aid} 不存在"}
                return self._confirm(c, app, payload or {})
        except CrewRuleError as exc:
            return {"ok": False, "message": str(exc)}

    def _evaluate(self, c: dict[str, list[dict[str, Any]]], app: dict[str, Any], commitment_key: Any = None) -> dict[str, Any]:
        team = self._team_by_id(c, app["team_id"])
        cmt = self._commitment_by_key(c, commitment_key) if commitment_key not in (None, "") else None
        if cmt is None:
            valid = [x for x in c["crew_commitments"] if x.get("team_id") == app["team_id"] and x.get("status") == CMT_VALID]
            cmt = max(valid, key=lambda x: int(x["id"]), default=None)
        if cmt is None:
            return {"ok": False, "can_confirm": False, "message": "班组尚无有效布场人力承诺", "check": None, "commitment": None}
        try:
            app_start, app_end = parse_dt(app["window_start"]), parse_dt(app["window_end"])
            cmt_start, cmt_end = parse_dt(cmt["window_start"]), parse_dt(cmt["window_end"])
        except CrewRuleError as exc:
            return {"ok": False, "can_confirm": False, "message": str(exc), "check": None, "commitment": cmt}

        reasons: list[str] = []
        if cmt.get("status") != CMT_VALID:
            reasons.append(f"承诺 {cmt['code']} 不是有效承诺（当前状态：{cmt.get('status')}）")
        if not window_contains(cmt_start, cmt_end, app_start, app_end):
            reasons.append(
                f"申请时段 {app['window_start']}~{app['window_end']} 超出承诺 {cmt['code']} "
                f"的服务时段 {cmt['window_start']}~{cmt['window_end']}"
            )
        missing_quals = qualification_coverage(app.get("required_qualifications"), cmt.get("qualifications"))
        if missing_quals:
            reasons.append(f"承诺资质缺少现场要求：{'、'.join(missing_quals)}")

        capacity = evaluate_capacity(
            cmt, c["crew_locks"], app["window_start"], app["window_end"],
            int(app["required_headcount"]), exclude_application_id=app["id"],
        )
        reasons.extend(capacity["reasons"])
        sufficient = not reasons
        return {
            "ok": True,
            "can_confirm": sufficient,
            "message": "核对通过" if sufficient else "核对未通过：" + "；".join(reasons),
            "check": {
                "at": now_text(),
                "ok": sufficient,
                "reasons": reasons,
                "capacity": capacity,
                "missing_qualifications": missing_quals,
                "triple": {
                    "commitment_id": cmt["id"],
                    "commitment_code": cmt["code"],
                    "version": cmt.get("version"),
                    "headcount": cmt["headcount"],
                    "window_start": cmt["window_start"],
                    "window_end": cmt["window_end"],
                    "qualifications": cmt["qualifications"],
                },
            },
            "commitment": cmt,
            "team": team,
        }

    def _confirm(self, c: dict[str, list[dict[str, Any]]], app: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
        # 已开具回执的申请重复确认：幂等返回原回执，不再占一次人力/锁定。
        if app.get("status") in (APP_READY, APP_STARTED) and app.get("receipt"):
            lock = next((l for l in c["crew_locks"] if l.get("id") == app.get("lock_id")), None)
            return {
                "ok": True,
                "already_confirmed": True,
                "message": f"申请 {app['code']} 已持有可施工回执 {app['receipt'].get('no')}，重复确认不重复锁定人力。",
                "application": app,
                "receipt": app["receipt"],
                "lock": lock,
            }
        if app.get("status") == APP_WITHDRAWN:
            return {"ok": False, "message": f"申请 {app['code']} 已撤回，不能确认排期", "application": app}

        evaluation = self._evaluate(c, app, values.get("commitment_id"))
        if not evaluation.get("can_confirm"):
            check = evaluation.get("check") or {"ok": False, "reasons": [evaluation.get("message", "核对未通过")]}
            check["at"] = now_text()
            app["status"] = APP_SHORT
            app["last_check"] = check
            app["events"].append(event(
                "确认排期核对未通过",
                "；".join(check.get("reasons") or [evaluation.get("message", "人力不足")])
                + "。申请保留为「不足改排」，可安排新施工窗口或恢复原申请。",
            ))
            return {
                "ok": False,
                "message": (
                    f"排期统筹核对布场人力承诺未通过：{'；'.join(check.get('reasons') or [evaluation.get('message')])}。"
                    f"申请 {app['code']} 未开具可施工回执，已保留原申请并标记「不足改排」，"
                    "可安排新的施工窗口，或调用恢复原申请后重新确认。"
                ),
                "application": app,
                "check": check,
                "reschedulable": True,
            }

        cmt = evaluation["commitment"]
        team = evaluation["team"]
        required = int(app["required_headcount"])
        lock_id = max((row["id"] for row in c["crew_locks"]), default=0) + 1
        lock_code = f"LOCK-{app['code']}-{lock_id:03d}"
        slots = []
        for index in range(required):
            planned = (cmt.get("members") or [])[index] if index < len(cmt.get("members") or []) else None
            slots.append({
                "slot_no": index + 1,
                "planned_member_id": (planned or {}).get("member_id"),
                "planned_name": (planned or {}).get("name"),
                "state": "待签到",
                "actual_member_id": None,
                "actual_name": None,
                "checkin_id": None,
            })
        lock = {
            "id": lock_id,
            "code": lock_code,
            "application_id": app["id"],
            "application_code": app["code"],
            "team_id": team["id"],
            "commitment_id": cmt["id"],
            "headcount": required,
            "window_start": app["window_start"],
            "window_end": app["window_end"],
            "status": LOCK_ACTIVE,
            "commitment_triple": {
                "quote_no": (cmt.get("quote_ref") or {}).get("no"),
                "quoted_headcount": cmt.get("quoted_headcount"),
                "commitment_headcount": cmt["headcount"],
                "window_start": cmt["window_start"],
                "window_end": cmt["window_end"],
                "qualifications": list(cmt.get("qualifications") or []),
                "commitment_code": cmt["code"],
                "commitment_version": cmt.get("version"),
            },
            "slots": slots,
            "created_at": now_text(),
        }
        c["crew_locks"].append(lock)

        receipt_no = f"SG-{app['code']}-{lock_id:03d}"
        receipt = {
            "no": receipt_no,
            "issued_at": now_text(),
            "commitment_id": cmt["id"],
            "commitment_code": cmt["code"],
            "commitment_version": cmt.get("version"),
            "team_code": team["code"],
            "headcount": required,
            "window_start": app["window_start"],
            "window_end": app["window_end"],
            "qualifications": list(app.get("required_qualifications") or cmt.get("qualifications") or []),
            "lock_code": lock_code,
        }
        app["status"] = APP_READY
        app["commitment_id"] = cmt["id"]
        app["lock_id"] = lock_id
        app["receipt"] = receipt
        app["confirmed_at"] = receipt["issued_at"]
        app["last_check"] = evaluation["check"]
        app["events"].append(event(
            "确认排期",
            f"核对承诺 {cmt['code']}（v{cmt.get('version')}）通过，锁定 {required} 人，"
            f"开具可施工回执 {receipt_no}。",
        ))
        return {
            "ok": True,
            "message": (
                f"排期确认通过，已开具可施工回执 {receipt_no}：{team['name']} 为本任务锁定 {required} 名搭建人员，"
                f"时段 {app['window_start']}~{app['window_end']}，资质 {'、'.join(app.get('required_qualifications') or []) or '按承诺'}；"
                "采用的班组人数、服务时段与现场资质均出自同一项有效承诺 "
                f"{cmt['code']}（第{cmt.get('version')}版），重叠时段产能核对一致。"
            ),
            "application": app,
            "lock": lock,
            "receipt": receipt,
            "check": evaluation["check"],
        }

    def restore_application(self, aid: Any) -> dict[str, Any]:
        with store.edit_many(COLLECTION_KEYS) as c:
            app = self._find_application(c, aid)
            if app is None:
                return {"ok": False, "message": f"布置申请 {aid} 不存在"}
            if app.get("status") not in (APP_SHORT, APP_WAIT):
                return {"ok": False, "message": f"申请 {app['code']} 当前状态为「{app['status']}」，无需恢复原申请"}
            app["status"] = APP_WAIT
            app["events"].append(event("恢复原申请", "保留原施工窗口与申请内容，恢复为待回执，可重新确认或安排新窗口。"))
            return {"ok": True, "message": f"原申请 {app['code']} 已恢复（窗口 {app['window_start']}~{app['window_end']}），可重新确认排期。", "application": app}

    def reschedule_application(self, aid: Any, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            with store.edit_many(COLLECTION_KEYS) as c:
                app = self._find_application(c, aid)
                if app is None:
                    return {"ok": False, "message": f"布置申请 {aid} 不存在"}
                if app.get("status") not in (APP_SHORT, APP_WAIT):
                    return {"ok": False, "message": f"申请 {app['code']} 当前状态为「{app['status']}」，不能改排"}
                try:
                    ws = norm_dt(payload["window_start"])
                    we = norm_dt(payload["window_end"])
                    if parse_dt(we) <= parse_dt(ws):
                        raise CrewRuleError("新施工窗口结束时间必须晚于开始时间")
                except CrewRuleError as exc:
                    return {"ok": False, "message": str(exc)}
                if not app.get("original_window"):
                    app["original_window"] = {"start": app["window_start"], "end": app["window_end"]}
                app["window_start"] = ws
                app["window_end"] = we
                app["rescheduled"] = True
                app["status"] = APP_WAIT
                app["events"].append(event(
                    "安排新施工窗口",
                    f"原窗口 {app['original_window']['start']}~{app['original_window']['end']} 保留，"
                    f"改排至 {ws}~{we}；{str(payload.get('reason') or '班组不足，调整窗口').strip()}",
                ))
                if payload.get("auto_confirm", True):
                    return self._confirm(c, app, payload)
                return {"ok": True, "message": f"申请 {app['code']} 已安排新窗口 {ws}~{we} 并恢复原申请，待确认排期。", "application": app}
        except CrewRuleError as exc:
            return {"ok": False, "message": str(exc)}

    def start_application(self, aid: Any) -> dict[str, Any]:
        with store.edit_many(COLLECTION_KEYS) as c:
            app = self._find_application(c, aid)
            if app is None:
                return {"ok": False, "message": f"布置申请 {aid} 不存在"}
            if app.get("status") not in (APP_READY, APP_STARTED):
                return {"ok": False, "message": f"申请 {app['code']} 尚未取得可施工回执，不能开工"}
            app["status"] = APP_STARTED
            app["events"].append(event("班组开工", "班组已到场开工，实际签到记录保留。"))
            return {"ok": True, "message": f"申请 {app['code']} 班组已开工。", "application": app}

    # ---------- 签到 / 替班 / 回签 ----------

    def checkin(self, aid: Any, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            with store.edit_many(COLLECTION_KEYS) as c:
                return self._sign(c, aid, payload, kind="签到", repeat=False)
        except CrewRuleError as exc:
            return {"ok": False, "message": str(exc)}

    def resign(self, aid: Any, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            with store.edit_many(COLLECTION_KEYS) as c:
                return self._sign(c, aid, payload, kind="回签", repeat=True)
        except CrewRuleError as exc:
            return {"ok": False, "message": str(exc)}

    def _sign(
        self, c: dict[str, list[dict[str, Any]]], aid: Any,
        payload: dict[str, Any], *, kind: str, repeat: bool,
    ) -> dict[str, Any]:
        app = self._find_application(c, aid)
        if app is None:
            return {"ok": False, "message": f"布置申请 {aid} 不存在"}
        lock = self._active_lock(c, app)
        if lock is None:
            return {"ok": False, "message": f"申请 {app['code']} 还没有生效的排期锁定，不能签到/回签"}
        team = self._team_by_id(c, app["team_id"])
        member = self._resolve_person(c, team, lock, payload)
        if member is None:
            return {"ok": False, "message": "无法确定签到人员：请提供 member_id 或 member_name"}
        mid, name, quals = member["member_id"], member["name"], member.get("qualifications") or []

        prior = next(
            (ck for ck in c["crew_checkins"]
             if ck.get("application_id") == app["id"] and str(ck.get("member_id")) == str(mid)
             and ck.get("kind") in ("签到", "替班")),
            None,
        )
        if repeat and prior is None:
            return {"ok": False, "message": f"{name} 在申请 {app['code']} 下没有首次签到记录，不能回签"}
        if prior is not None and not repeat:
            return {
                "ok": True,
                "duplicate": True,
                "message": f"{name} 已在申请 {app['code']} 完成签到（{prior.get('kind')} {prior.get('at')}），重复签到不重复占用人力。",
                "checkin": prior,
                "occupancy": self._occupancy(lock),
            }

        if repeat:
            # 重复回签只是到场心跳：定位该人员已占用的工位并留痕，
            # 不挑选/占用新工位，因此工位全部满员时回签依然成立且不增人力。
            assigned_slot = next(
                (slot for slot in (lock.get("slots") or [])
                 if str(slot.get("actual_member_id") or "") == str(mid)),
                None,
            )
            checkin_id = max((row["id"] for row in c["crew_checkins"]), default=0) + 1
            record = {
                "id": checkin_id,
                "code": f"CI-{checkin_id:04d}",
                "team_id": team["id"],
                "commitment_id": lock.get("commitment_id"),
                "application_id": app["id"],
                "lock_id": lock["id"],
                "slot_no": (assigned_slot or {}).get("slot_no") or prior.get("slot_no"),
                "member_id": mid,
                "member_name": name,
                "kind": "回签",
                "replaces_member_id": None,
                "at": str(payload.get("at") or now_text()),
                "duplicate": True,
                "duplicate_of": prior.get("id") if prior else None,
                "qualifications": quals,
                "note": str(payload.get("note") or "重复回签，不新增人力占用").strip(),
            }
            c["crew_checkins"].append(record)
            if app.get("status") == APP_READY:
                app["status"] = APP_STARTED
            return {
                "ok": True,
                "duplicate": True,
                "message": f"{name} 回签已记录（重复回签不占一次人力），当前工位占用不变。",
                "checkin": record,
                "occupancy": self._occupancy(lock),
            }

        slot = self._pick_slot(lock, payload, mid)
        if slot is None:
            return {"ok": False, "message": f"锁定 {lock['headcount']} 个工位均已有人签到，不能再登记人力"}
        if slot.get("actual_member_id") and str(slot["actual_member_id"]) != str(mid):
            return {"ok": False,
                    "message": f"工位 {slot['slot_no']} 已由 {slot.get('actual_name')} 签到占用，重复回签不替换、不占新名额"}

        checkin_id = max((row["id"] for row in c["crew_checkins"]), default=0) + 1
        record = {
            "id": checkin_id,
            "code": f"CI-{checkin_id:04d}",
            "team_id": team["id"],
            "commitment_id": lock.get("commitment_id"),
            "application_id": app["id"],
            "lock_id": lock["id"],
            "slot_no": slot["slot_no"],
            "member_id": mid,
            "member_name": name,
            "kind": kind if repeat else "签到",
            "replaces_member_id": None,
            "at": str(payload.get("at") or now_text()),
            "duplicate": bool(repeat),
            "duplicate_of": prior.get("id") if repeat and prior else None,
            "qualifications": quals,
            "note": str(payload.get("note") or ("重复回签" if repeat else "现场实际签到")).strip(),
        }
        c["crew_checkins"].append(record)
        if not repeat:
            slot["state"] = "已签到"
            slot["actual_member_id"] = mid
            slot["actual_name"] = name
            slot["checkin_id"] = checkin_id
        # 回签只留痕，不改变工位占用。
        if app.get("status") == APP_READY:
            app["status"] = APP_STARTED
            app["events"].append(event("班组开工", f"{name} 首次现场签到，班组开工，实际签到保留。"))
        return {
            "ok": True,
            "duplicate": False,
            "message": (f"{name} 回签已记录（不新增人力占用）" if repeat
                        else f"{name} 签到成功，登记到工位 {slot['slot_no']}"),
            "checkin": record,
            "slot": slot,
            "occupancy": self._occupancy(lock),
        }

    def substitute(self, aid: Any, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            with store.edit_many(COLLECTION_KEYS) as c:
                app = self._find_application(c, aid)
                if app is None:
                    return {"ok": False, "message": f"布置申请 {aid} 不存在"}
                lock = self._active_lock(c, app)
                if lock is None:
                    return {"ok": False, "message": f"申请 {app['code']} 还没有生效的排期锁定，不能安排替班"}
                team = self._team_by_id(c, app["team_id"])

                target_slot = self._pick_target_slot(lock, payload, c, app)
                if isinstance(target_slot, dict) and target_slot.get("error"):
                    return {"ok": False, "message": target_slot["error"]}
                if target_slot is None:
                    return {"ok": False, "message": "没有尚未施工的空位可供替班：替班只补尚未施工的人员。"}

                sub_payload = payload.get("substitute") if isinstance(payload.get("substitute"), dict) else payload
                sub = self._resolve_person(c, team, lock, sub_payload, id_keys=("substitute_member_id", "member_id"))
                if sub is None:
                    return {"ok": False, "message": "请提供替班人员 substitute（member_id/name/qualifications）"}
                gap = qualification_coverage(app.get("required_qualifications"), sub.get("qualifications"))
                if gap:
                    return {"ok": False, "message": f"替班人员 {sub['name']} 缺少现场资质：{'、'.join(gap)}"}

                checkin_id = max((row["id"] for row in c["crew_checkins"]), default=0) + 1
                replaces = target_slot.get("planned_member_id") or payload.get("target_member_id")
                record = {
                    "id": checkin_id,
                    "code": f"CI-{checkin_id:04d}",
                    "team_id": team["id"],
                    "commitment_id": lock.get("commitment_id"),
                    "application_id": app["id"],
                    "lock_id": lock["id"],
                    "slot_no": target_slot["slot_no"],
                    "member_id": sub["member_id"],
                    "member_name": sub["name"],
                    "kind": "替班",
                    "replaces_member_id": replaces,
                    "at": str(payload.get("at") or now_text()),
                    "duplicate": False,
                    "note": str(payload.get("reason") or f"替班补充工位 {target_slot['slot_no']}（原计划 {target_slot.get('planned_name') or replaces} 尚未施工）").strip(),
                }
                c["crew_checkins"].append(record)
                target_slot["state"] = "已替班"
                target_slot["actual_member_id"] = sub["member_id"]
                target_slot["actual_name"] = sub["name"]
                target_slot["checkin_id"] = checkin_id
                if app.get("status") == APP_READY:
                    app["status"] = APP_STARTED
                app["events"].append(event(
                    "安排替班",
                    f"工位 {target_slot['slot_no']} 原人员 {target_slot.get('planned_name') or replaces} 尚未施工，"
                    f"由 {sub['name']} 替班补齐；已开工人员的实际签到保留。",
                ))
                return {
                    "ok": True,
                    "message": f"替班已登记：{sub['name']} 补齐工位 {target_slot['slot_no']} 的尚未施工缺口，人力名额不增加。",
                    "checkin": record,
                    "slot": target_slot,
                    "occupancy": self._occupancy(lock),
                }
        except CrewRuleError as exc:
            return {"ok": False, "message": str(exc)}

    @staticmethod
    def _active_lock(c: dict[str, list[dict[str, Any]]], app: dict[str, Any]) -> dict[str, Any] | None:
        lock = next((l for l in c["crew_locks"] if l.get("id") == app.get("lock_id")), None)
        if lock and lock.get("status") == LOCK_ACTIVE:
            return lock
        return next(
            (l for l in c["crew_locks"]
             if l.get("application_id") == app["id"] and l.get("status") == LOCK_ACTIVE),
            None,
        )

    @staticmethod
    def _resolve_person(
        c: dict[str, list[dict[str, Any]]], team: dict[str, Any],
        lock: dict[str, Any], payload: dict[str, Any],
        *, id_keys: tuple[str, ...] = ("member_id",),
    ) -> dict[str, Any] | None:
        cmt = next((x for x in c["crew_commitments"] if x["id"] == lock.get("commitment_id")), None)
        roster: dict[str, dict[str, Any]] = {m["member_id"]: m for m in team.get("members") or []}
        for m in (cmt or {}).get("members") or []:
            roster.setdefault(m["member_id"], m)
        for ck in c["crew_checkins"]:
            if ck.get("application_id") == lock.get("application_id"):
                roster.setdefault(str(ck.get("member_id")), {
                    "member_id": str(ck.get("member_id")), "name": ck.get("member_name"),
                    "qualifications": ck.get("qualifications") or [],
                })
        mid = None
        for key in id_keys:
            if payload.get(key) not in (None, ""):
                mid = str(payload[key])
                break
        name = str(payload.get("member_name") or payload.get("name") or "").strip()
        quals = payload.get("qualifications")
        if mid and mid in roster:
            person = deepcopy(roster[mid])
            if name:
                person["name"] = name
            if isinstance(quals, list):
                person["qualifications"] = [str(x).strip() for x in quals if str(x).strip()]
            return person
        if name:
            for person in roster.values():
                if person.get("name") == name:
                    return deepcopy(person)
            return {
                "member_id": mid or f"X-{name}",
                "name": name,
                "qualifications": [str(x).strip() for x in (quals or []) if str(x).strip()],
            }
        if mid:
            return {"member_id": mid, "name": mid, "qualifications": []}
        return None

    @staticmethod
    def _pick_slot(lock: dict[str, Any], payload: dict[str, Any], mid: str) -> dict[str, Any] | None:
        slots = lock.get("slots") or []
        slot_no = payload.get("slot_no")
        if slot_no not in (None, ""):
            try:
                target_no = int(slot_no)
            except (TypeError, ValueError):
                target_no = None
            slot = next((s for s in slots if s.get("slot_no") == target_no), None)
            if slot is not None and not slot.get("actual_member_id"):
                return slot
            if slot is not None and str(slot.get("actual_member_id")) == str(mid):
                return slot
            return slot  # 调用方据 actual_member_id 判重/报错
        slot = next((s for s in slots if s.get("planned_member_id") == mid and not s.get("actual_member_id")), None)
        if slot:
            return slot
        return next((s for s in slots if not s.get("actual_member_id")), None)

    @staticmethod
    def _pick_target_slot(
        lock: dict[str, Any], payload: dict[str, Any],
        c: dict[str, list[dict[str, Any]]], app: dict[str, Any],
    ) -> dict[str, Any] | None:
        slots = lock.get("slots") or []
        target_no = payload.get("target_slot_no") or payload.get("slot_no")
        if target_no not in (None, ""):
            try:
                no = int(target_no)
            except (TypeError, ValueError):
                no = None
            slot = next((s for s in slots if s.get("slot_no") == no), None)
            if slot is None:
                return {"error": f"工位 {target_no} 不存在于锁定 {lock.get('code')}"}
            if slot.get("actual_member_id"):
                return {"error": f"工位 {no} 已由 {slot.get('actual_name')} 签到开工，实际签到保留，不能替班"}
            return slot
        target_member = payload.get("target_member_id")
        if target_member not in (None, ""):
            slot = next(
                (s for s in slots
                 if s.get("planned_member_id") == str(target_member)
                 or s.get("actual_member_id") == str(target_member)),
                None,
            )
            prior = next(
                (ck for ck in c["crew_checkins"]
                 if ck.get("application_id") == app["id"] and str(ck.get("member_id")) == str(target_member)
                 and ck.get("kind") in ("签到", "替班")),
                None,
            )
            if (slot and slot.get("actual_member_id")) or prior:
                name = (slot or {}).get("actual_name") or (prior or {}).get("member_name") or target_member
                return {"error": f"{name} 已实际签到/施工，签到记录保留；替班只补尚未施工的人员"}
            if slot is None:
                return {"error": f"锁定名单中没有成员 {target_member} 的工位"}
            return slot
        return next((s for s in slots if not s.get("actual_member_id")), None)

    # ---------- 场景重置（供演示与验收脚本重复执行） ----------

    def reset_scenario(self) -> dict[str, Any]:
        with store.edit_many(COLLECTION_KEYS) as c:
            for key in COLLECTION_KEYS:
                c[key] = deepcopy(CREW_COLLECTIONS[key])
        return self.state()


crew_service = CrewLockService()
