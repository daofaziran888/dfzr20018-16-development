"""同车批量装车接口：待装订单多选、批量装车、重提对账、接续车与回执查核。

路由层只做报文解析，全部业务判断在 app.services.loading 中。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from app.services.loading import loading_service

router = APIRouter(prefix="/api/loading", tags=["同车批量装车"])


class LoadingLine(BaseModel):
    采购订单: str
    现场实交箱数: int = Field(ge=0)


class BatchSubmitPayload(BaseModel):
    承运单位: str
    车牌号: str
    lines: list[LoadingLine]


class BatchResubmitPayload(BaseModel):
    lines: list[LoadingLine]


class FollowupBatchPayload(BaseModel):
    车牌号: str


class FollowupLoadPayload(BaseModel):
    采购订单: str
    现场实交箱数: int = Field(ge=1)


def _fail(message: str) -> dict[str, Any]:
    return {"ok": False, "message": message}


@router.get("/pending")
def pending_orders(
    carrier: str = Query(..., alias="承运单位"),
) -> dict[str, Any]:
    """按承运单位多选待装采购订单入口。"""
    return loading_service.pending_orders(carrier)


@router.post("/batches")
def submit_batch(payload: BatchSubmitPayload) -> dict[str, Any]:
    """一次提交同车多条订单的现场实交箱数，返回按采购逐条落账的批装确认响应。"""
    data = payload.model_dump()
    result, errors = loading_service.submit_batch(data)
    if errors:
        return _fail("；".join(errors))
    return {"ok": True, "message": "同车批量装车已确认", **result}


@router.get("/batches")
def list_batches() -> dict[str, Any]:
    return loading_service.list_batches()


@router.get("/batches/{batch_no}")
def get_batch(batch_no: str) -> dict[str, Any]:
    batch = loading_service.get_batch(batch_no)
    if batch is None:
        return _fail(f"批装单 {batch_no} 不存在")
    return {"ok": True, "批装单": batch}


@router.post("/batches/{batch_no}/resubmit")
def resubmit_batch(batch_no: str, payload: BatchResubmitPayload) -> dict[str, Any]:
    """重提整车：幂等对账，已实交箱不重复记账。"""
    result, errors = loading_service.resubmit_batch(
        batch_no, [line.model_dump() for line in payload.lines]
    )
    if errors:
        return _fail("；".join(errors))
    return {"ok": True, "message": "批装单已按重提内容对账", **result}


@router.post("/batches/{batch_no}/followup")
def create_followup_batch(batch_no: str, payload: FollowupBatchPayload) -> dict[str, Any]:
    """授权下一辆空位车承接：生成接续批装与接续承运单，原车承运单失效。"""
    batch, errors = loading_service.create_followup_batch(batch_no, payload.车牌号)
    if errors:
        return _fail("；".join(errors))
    return {"ok": True, "message": "接续车承接办理结果已生成", "批装单": batch}


@router.post("/batches/{batch_no}/followup-load")
def followup_load(batch_no: str, payload: FollowupLoadPayload) -> dict[str, Any]:
    """库管凭当前有效承运单办理下一次实际装车。"""
    result, errors = loading_service.followup_load(
        batch_no, payload.采购订单, payload.现场实交箱数
    )
    if errors:
        return _fail("；".join(errors))
    return {"ok": True, "message": "接续装车已确认并生成同车回执", **result}


@router.get("/carrier-orders/{batch_no}")
def active_carrier_order(batch_no: str) -> dict[str, Any]:
    """核对当前可用哪张承运单。"""
    return loading_service.active_carrier_order(batch_no)


@router.get("/receipts/{purchase_no}")
def receipts_of_order(purchase_no: str) -> dict[str, Any]:
    """采购侧凭同车装车回执查核每笔实际已发。"""
    return loading_service.receipts_of_order(purchase_no)
