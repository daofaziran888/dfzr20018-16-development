"""采购订单领域服务：校验仓储批次存在才允许下达订单，退货影响订单状态。

采购订单按箱履约：同车装车回执逐条消费后，在订单上分别记录
实际已发箱数与待交箱数；「撤回后续交付」只冻结尚未实交的部分，
已凭同车回执实交的箱继续算履约。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store

# 订单维度的装车办理结果（由同车装车回执维护，订单只消费结果）。
LOADING_OPEN = "待装车"
LOADING_PARTIAL = "部分已交"
LOADING_FULL = "全部已交"
LOADING_WITHDRAWN = "后续已撤回"


class PurchaseService(BaseModuleService):
    MODULE = "purchase"
    ENTITY = "订单"
    OPERATION_TERM = "下达订单"
    LIST_FIELDS = [
        "采购商", "药材品种", "订购数量", "订购箱数", "交货日期", "登记编号",
        "负责人", "生效版本", "实际已发箱数", "待交箱数", "装车结果", "备注说明",
    ]
    REQUIRED_FIELDS = ["采购商", "药材品种", "订购数量"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "下达订单": "已确认",
        "提交确认": "待确认",
        "撤回记录": "已撤回",
        "撤回后续交付": "已撤回",
    }
    NEGATIVE_ACTIONS = ["撤回记录", "撤回后续交付"]
    ACTION_HOLD = None

    def _validate_entry(self, values: dict[str, Any]) -> list[str]:
        errors = []
        warehouse_id = values.get("关联仓储批次")
        if warehouse_id:
            wh = store.find_by_field("warehouse", "登记编号", warehouse_id)
            if wh is None:
                errors.append(f"仓储批次 {warehouse_id} 不存在")
            elif wh.get("status") != "已确认":
                errors.append(f"仓储批次 {warehouse_id} 状态为 {wh.get('status')}，需先确认入库")
        boxes = self._as_int(values.get("订购箱数"))
        if values.get("订购箱数") not in (None, "") and boxes is None:
            errors.append("订购箱数必须是非负整数")
        elif boxes is not None and boxes <= 0:
            errors.append("订购箱数必须大于 0")
        return errors

    def _validate_action(self, entry: dict[str, Any], action: str) -> str | None:
        if action in ("下达订单", "提交确认"):
            warehouse_id = entry.get("关联仓储批次")
            if warehouse_id:
                wh = store.find_by_field("warehouse", "登记编号", warehouse_id)
                if wh and wh.get("status") != "已确认":
                    return f"仓储批次 {warehouse_id} 未确认，无法{action}"
        if action == "撤回后续交付":
            if entry.get("status") == "已撤回":
                return f"采购订单 {entry.get('登记编号')} 已撤回，不能重复撤回"
            if self._as_int(entry.get("订购箱数")) is None:
                return (
                    f"采购订单 {entry.get('登记编号')} 未登记订购箱数，"
                    "无同车装车履约可撤回"
                )
        return None

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, errors = super()._create_entry(values)
        if entry is None:
            return entry, errors
        boxes = self._as_int(values.get("订购箱数"))
        entry["订购箱数"] = boxes if boxes is not None else None
        entry["实际已发箱数"] = 0
        entry["待交箱数"] = boxes if boxes is not None else None
        entry["装车结果"] = LOADING_OPEN if boxes is not None else None
        return entry, []

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        if action != "撤回后续交付":
            return super()._run_action(entry_id, action)

        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        action_error = self._validate_action(entry, action)
        if action_error:
            return None, action_error

        ordered = self._as_int(entry.get("订购箱数")) or 0
        delivered = self._as_int(entry.get("实际已发箱数")) or 0
        # 撤回只冻结尚未实交的箱：已凭同车回执实交的部分保留履约。
        entry["待交箱数"] = 0
        entry["装车结果"] = (
            LOADING_PARTIAL if delivered > 0 and delivered < ordered else LOADING_WITHDRAWN
        )
        if delivered >= ordered:
            entry["装车结果"] = LOADING_FULL
        entry["状态备注"] = (
            f"撤回后续交付：已实交 {delivered} 箱继续履约，剩余 {ordered - delivered} 箱不再交付"
        )
        entry["status"] = self.ACTION_RULES[action]
        entry["pending"] = False
        entry["abnormal"] = True
        return entry, (
            f"订单后续交付已撤回：{entry.get('登记编号')} 已实交 {delivered} 箱保留，"
            f"未实交 {ordered - delivered} 箱不计履约"
        )

    @staticmethod
    def _as_int(value: Any) -> int | None:
        if value is None or value == "":
            return None
        try:
            number = int(value)
        except (TypeError, ValueError):
            return None
        return number if number >= 0 else None
