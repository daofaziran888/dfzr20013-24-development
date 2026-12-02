"""排期统筹领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

“确认排期”在绑定了布场班组申请的时间节点上，改为核对班组可兑现排期锁定：
校验同一项有效承诺的人数/时段/资质、重叠时段产能，成功后开具可施工回执；
班组不足时申请保留为「不足改排」，并支持恢复原申请与安排新施工窗口。
"""
from __future__ import annotations

from typing import Any

from app.crew.service import crew_service
from app.services.base import BaseModuleService
from app.store import store


class RehearsalScheduleService(BaseModuleService):
    MODULE = "rehearsal_schedule"
    ENTITY = "时间节点"
    OPERATION_TERM = "确认排期"
    ACTION_HOLD = None
    LIST_FIELDS = ["任务名称", "开始时间", "截止时间", "前置依赖", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["任务名称", "开始时间", "截止时间"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认排期": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    CREW_RESTORE_ACTIONS = {"恢复原申请"}
    CREW_RESCHEDULE_ACTIONS = {"安排新施工窗口", "安排新窗口", "改排新窗口"}
    CREW_CHECK_ACTIONS = {"核对布场承诺", "排期核对"}

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any] | None]:
        values = values or {}

        if action in self.CREW_RESTORE_ACTIONS:
            return self._crew_restore(entry_id, values)
        if action in self.CREW_RESCHEDULE_ACTIONS:
            return self._crew_reschedule(entry_id, values)
        if action in self.CREW_CHECK_ACTIONS:
            return self._crew_check(entry_id, values)
        if action == "确认排期":
            row = store.find(self.MODULE, entry_id)
            app = self._resolve_app(entry_id, row, values)
            if app is not None:
                return self._crew_confirm(entry_id, row, app, values)
        entry, message = super().run_action(entry_id, action, values)
        return entry, message, None

    @staticmethod
    def _resolve_app(entry_id: int, row: dict[str, Any] | None, values: dict[str, Any]) -> dict[str, Any] | None:
        key = values.get("application_id") or (row or {}).get("crew_application_code")
        if key:
            app = crew_service.get_application(key)
            if app is not None:
                return app
        return crew_service.application_by_schedule_entry(entry_id)

    def _crew_confirm(
        self, entry_id: int, row: dict[str, Any] | None,
        app: dict[str, Any], values: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any] | None]:
        result = crew_service.confirm_application(app["code"], values)
        if not result.get("ok"):
            # 班组不足：时间节点保持待确认，原申请在班组领域保留并标记不足改排。
            return None, result.get("message", "排期核对未通过"), {"crew": result}

        receipt = result.get("receipt") or {}
        with store.edit(self.MODULE):
            node = store.find(self.MODULE, entry_id)
            if node is not None:
                node["status"] = "已确认"
                node["pending"] = False
                node["abnormal"] = False
                node["crew_application_code"] = app["code"]
                node["crew_receipt_no"] = receipt.get("no")
                node["crew_commitment_code"] = receipt.get("commitment_code")
                node["crew_locked_headcount"] = receipt.get("headcount")
                node["生效版本"] = f"已回执 {receipt.get('no', '')}".strip()
        updated = store.find(self.MODULE, entry_id)
        return updated, result["message"], {"crew": result}

    def _crew_restore(
        self, entry_id: int, values: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any] | None]:
        row = store.find(self.MODULE, entry_id)
        app = self._resolve_app(entry_id, row, values)
        if app is None:
            return None, f"时间节点 {entry_id} 未关联班组布置申请", None
        result = crew_service.restore_application(app["code"])
        if not result.get("ok"):
            return None, result.get("message", "恢复原申请失败"), {"crew": result}
        with store.edit(self.MODULE):
            node = store.find(self.MODULE, entry_id)
            if node is not None:
                node["status"] = "待确认"
                node["pending"] = True
        updated = store.find(self.MODULE, entry_id)
        return updated, result["message"], {"crew": result}

    def _crew_reschedule(
        self, entry_id: int, values: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any] | None]:
        row = store.find(self.MODULE, entry_id)
        app = self._resolve_app(entry_id, row, values)
        if app is None:
            return None, f"时间节点 {entry_id} 未关联班组布置申请", None
        result = crew_service.reschedule_application(app["code"], values)
        if not result.get("ok"):
            return None, result.get("message", "安排新窗口失败"), {"crew": result}
        app_after = result.get("application") or {}
        with store.edit(self.MODULE):
            node = store.find(self.MODULE, entry_id)
            if node is not None:
                node["开始时间"] = app_after.get("window_start") or node.get("开始时间")
                node["截止时间"] = app_after.get("window_end") or node.get("截止时间")
                if app_after.get("status") == "可施工" and result.get("receipt"):
                    node["status"] = "已确认"
                    node["pending"] = False
                    node["crew_receipt_no"] = result["receipt"].get("no")
                    node["crew_commitment_code"] = result["receipt"].get("commitment_code")
                else:
                    node["status"] = "待确认"
                    node["pending"] = True
        updated = store.find(self.MODULE, entry_id)
        return updated, result["message"], {"crew": result}

    def _crew_check(
        self, entry_id: int, values: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any] | None]:
        row = store.find(self.MODULE, entry_id)
        app = self._resolve_app(entry_id, row, values)
        if app is None:
            return None, f"时间节点 {entry_id} 未关联班组布置申请", None
        result = crew_service.check_application(app["code"], values)
        return row, result.get("message", "核对完成"), {"crew": result}
