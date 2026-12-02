"""供应商报价领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

报价单额外承担“布场班组报价 → 布场人力承诺”的入口：带参动作
「录入人力承诺 / 确认布场承诺 / 更正人力承诺 / 更正布场人数」分派到
班组可兑现排期锁定领域服务，承诺与排期共用同一份持久化数据。
"""
from __future__ import annotations

from typing import Any

from app.crew.service import crew_service
from app.services.base import BaseModuleService
from app.store import store


class VendorQuoteService(BaseModuleService):
    MODULE = "vendor_quote"
    ENTITY = "报价单"
    OPERATION_TERM = "比价确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["供应商名称", "服务品类", "单价明细", "总报价额", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["供应商名称", "服务品类", "单价明细"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"比价确认": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    CREW_COMMIT_ACTIONS = {"录入人力承诺", "确认布场承诺", "确认人力承诺", "锁定班组承诺"}
    CREW_CORRECT_ACTIONS = {"更正人力承诺", "更正布场人数", "更正班组人数", "更正人数"}

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any] | None]:
        values = values or {}
        if action in self.CREW_COMMIT_ACTIONS or action in self.CREW_CORRECT_ACTIONS:
            return self._crew_commitment_action(entry_id, action, values)
        entry, message = super().run_action(entry_id, action, values)
        return entry, message, None

    def _crew_commitment_action(
        self, entry_id: int, action: str, values: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any] | None]:
        quote = store.find(self.MODULE, entry_id)
        if quote is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档", None

        team = crew_service.team_by_quote(entry_id)
        team_id = values.get("team_id") or (team or {}).get("id")
        if not team_id:
            return None, f"报价单 {quote.get('登记编号', entry_id)} 尚未关联布场班组，无法兑现人力承诺", None

        if action in self.CREW_CORRECT_ACTIONS:
            cid = values.get("commitment_id")
            if cid in (None, ""):
                current = crew_service.current_commitment(int(team_id))
                cid = (current or {}).get("id")
            result = crew_service.correct_commitment(cid, values)
        else:
            result = crew_service.create_commitment(team_id, values)

        if not result.get("ok"):
            return None, result.get("message", "人力承诺操作失败"), {"crew": result}

        commitment = result["commitment"]
        with store.edit(self.MODULE):
            row = store.find(self.MODULE, entry_id)
            if row is not None:
                row["crew_team_code"] = (team or {}).get("code") or values.get("team_code")
                row["crew_commitment_code"] = commitment["code"]
                row["crew_headcount"] = commitment["headcount"]
                row["crew_commitment_status"] = commitment["status"]
                row["crew_window_start"] = commitment["window_start"]
                row["crew_window_end"] = commitment["window_end"]
                row["crew_qualifications"] = commitment["qualifications"]
                row["生效版本"] = f"v{commitment['version']}-到场{commitment['headcount']}人承诺"
                row["pending"] = row.get("status") != "已确认"

        updated = store.find(self.MODULE, entry_id)
        return updated, result["message"], {"crew": result}
