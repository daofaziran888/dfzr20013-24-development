"""班组可兑现排期锁定接口。

前缀 /api/crew-lock，与通用资源路由 /api/{module} 共存且先注册，
避免固定前缀被动态模块路径吞掉。所有业务回执沿用平台约定：
HTTP 200 + ``{ok, message, ...}``，规则不满足时 ``ok=false`` 并带结构化核对结果。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException
from fastapi.routing import APIRoute

from app.crew.service import crew_service

router = APIRouter(prefix="/api/crew-lock", tags=["班组可兑现排期锁定"])


@router.get("/state")
def get_state() -> dict[str, Any]:
    """两个入口共用的持久化快照：班组、承诺版本、申请、锁定、签到与对账。"""
    return crew_service.state()


@router.get("/reconciliation")
def get_reconciliation(team_id: int | None = None) -> dict[str, Any]:
    """场景对账：谁能开工、哪笔还可改排、旧承诺里实际用了谁、剩余名额。"""
    return crew_service.reconciliation(team_id)


@router.post("/reset")
def reset_scenario() -> dict[str, Any]:
    """恢复内置的 A/B 叙事场景，供演示与验收脚本重复执行。"""
    return crew_service.reset_scenario()


# ---------- 班组与报价快照 ----------

@router.get("/teams")
def list_teams() -> dict[str, Any]:
    return {"ok": True, "items": crew_service.list_teams()}


@router.post("/teams")
def register_team(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return crew_service.register_team(payload)


# ---------- 布场人力承诺 ----------

@router.get("/commitments")
def list_commitments(team_id: int | None = None, status: str | None = None) -> dict[str, Any]:
    return {"ok": True, "items": crew_service.list_commitments(team_id, status)}


@router.post("/commitments")
def create_commitment(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return crew_service.create_commitment(payload.get("team_id"), payload)


@router.post("/commitments/{cid}/correct")
def correct_commitment(cid: int | str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """供应商更正到场人力（如 8 人 → 6 人）：旧承诺保留，生成新版本唯一有效承诺。"""
    return crew_service.correct_commitment(cid, payload)


@router.post("/commitments/{cid}/withdraw")
def withdraw_commitment(cid: int | str) -> dict[str, Any]:
    return crew_service.withdraw_commitment(cid)


# ---------- 布置任务排期申请 ----------

@router.get("/applications")
def list_applications(team_id: int | None = None, status: str | None = None) -> dict[str, Any]:
    return {"ok": True, "items": crew_service.list_applications(team_id, status)}


@router.post("/applications")
def submit_application(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """提交布置任务申请；两个任务可同时提交，事务串行化保证产能判断一致。"""
    return crew_service.submit_application(payload)


@router.get("/applications/{aid}")
def get_application(aid: int | str) -> dict[str, Any]:
    app = crew_service.get_application(aid)
    if app is None:
        raise HTTPException(status_code=404, detail=f"布置申请 {aid} 不存在")
    return {"ok": True, "application": app, "checkins": crew_service.list_checkins(app["id"])}


@router.post("/applications/{aid}/check")
def check_application(aid: int | str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """排期核对预检：不落锁定、不开回执，返回重叠产能与资质一致性。"""
    return crew_service.check_application(aid, payload)


@router.post("/applications/{aid}/confirm")
def confirm_application(aid: int | str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """排期统筹点“确认排期”：核对有效承诺 → 重叠产能 → 锁定并开具可施工回执。"""
    return crew_service.confirm_application(aid, payload)


@router.post("/applications/{aid}/restore")
def restore_application(aid: int | str) -> dict[str, Any]:
    """班组不足后恢复原申请（保留原窗口与申请内容）。"""
    return crew_service.restore_application(aid)


@router.post("/applications/{aid}/reschedule")
def reschedule_application(aid: int | str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """安排新的施工窗口；默认随后自动重新核对并确认。"""
    return crew_service.reschedule_application(aid, payload)


@router.post("/applications/{aid}/start")
def start_application(aid: int | str) -> dict[str, Any]:
    return crew_service.start_application(aid)


# ---------- 签到 / 替班 / 回签 ----------

@router.get("/locks")
def list_locks() -> dict[str, Any]:
    return {"ok": True, "items": crew_service.list_locks()}


@router.get("/checkins")
def list_checkins(application_id: int | None = None) -> dict[str, Any]:
    return {"ok": True, "items": crew_service.list_checkins(application_id)}


@router.post("/applications/{aid}/checkin")
def checkin(aid: int | str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """实际签到；同一人重复签到幂等，不重复占用人力。"""
    return crew_service.checkin(aid, payload)


@router.post("/applications/{aid}/resign")
def resign(aid: int | str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """重复回签：只留痕，不新增人力占用。"""
    return crew_service.resign(aid, payload)


@router.post("/applications/{aid}/substitute")
def substitute(aid: int | str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """替班：只能补尚未施工的工位；已开工人员的实际签到保留。"""
    return crew_service.substitute(aid, payload)


# ---------------------------------------------------------------------------
# 下划线别名 /api/crew_lock/...：与连字符前缀共用同一组处理函数与持久化数据，
# 方便按模块 key 命名的验收脚本或两个业务入口直接访问。
# ---------------------------------------------------------------------------
alias_router = APIRouter(tags=["班组可兑现排期锁定（crew_lock 别名）"])


@alias_router.get("/api/crew_lock")
def crew_lock_index() -> dict[str, Any]:
    """模块 key 入口：返回申请列表与完整快照。"""
    return {"ok": True, "items": crew_service.list_applications(), "state": crew_service.state()}


for _route in list(router.routes):
    if not isinstance(_route, APIRoute):
        continue
    _alias_path = _route.path.replace("/api/crew-lock", "/api/crew_lock", 1)
    alias_router.add_api_route(
        _alias_path,
        _route.endpoint,
        methods=sorted(_route.methods or {"GET"}),
        response_model=_route.response_model,
        summary=_route.summary,
        description=_route.description,
        name=f"crew_lock_alias_{_route.name}",
    )

