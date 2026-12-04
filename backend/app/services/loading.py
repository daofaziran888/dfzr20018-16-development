"""同车批量装车领域服务。

出库发运按承运单位多选待装采购订单，一次提交同车多条订单的现场实交箱数。
关键不变量：

1. 同车批装与采购订单以「实交箱」关联，每笔采购各有自己的装车结果，
   批装确认响应按采购登记编号逐条落账，B 单的箱不会算到 A 单。
2. 每张同车装车回执只对应一笔采购的一次实际装车；采购订单消费回执，
   分别累计实际已发箱数和待交箱数。
3. 重提同一批装单按已确认实交数幂等对账：只对新增箱数补开回执，
   已实交箱不会被重复记一次。
4. 采购「撤回后续交付」生效后，未实交的箱不计履约，也不能再参与装车；
   同批其他订单（如 B 单）保留可继续安排交付的办理结果。
5. 同一批次链路只允许一张有效承运单：接续车承接时原车承运单失效，
   原车与接续车不能同时领取这批货。
"""
from __future__ import annotations

from datetime import date
from typing import Any

from app.services.purchase import (
    LOADING_FULL,
    LOADING_OPEN,
    LOADING_PARTIAL,
    LOADING_WITHDRAWN,
    PurchaseService,
)
from app.store import store

BATCH_MODULE = "loading_batch"
RECEIPT_MODULE = "loading_receipt"
CARRIER_MODULE = "carrier_order"

BATCH_OPEN = "待确认"
BATCH_CONFIRMED = "已确认"
BATCH_WITHDRAWN = "已撤回"

CARRIER_ORIGINAL = "原车承运单"
CARRIER_FOLLOWUP = "接续承运单"
CARRIER_ACTIVE = "有效"
CARRIER_VOID = "已失效"

LINE_PENDING = "待装车"
LINE_PARTIAL = "部分已交"
LINE_FULL = "全部已交"
LINE_BLOCKED = "撤回冻结"


def _as_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


class LoadingService:
    """同车批量装车的全部状态流转都集中在本服务，路由层不做业务判断。"""

    # ---- 查询 ----------------------------------------------------------------

    def pending_orders(self, carrier: str) -> dict[str, Any]:
        """按承运单位列出可多选的待装采购订单。

        可装条件：订单已确认、登记了订购箱数、未撤回后续交付、仍有待交箱，
        且承运单位与该订单既有发运安排一致（未安排发运的订单也可承运）。
        """
        carrier = (carrier or "").strip()
        items: list[dict[str, Any]] = []
        for po in store.rows("purchase"):
            ordered = _as_int(po.get("订购箱数"))
            if ordered is None or po.get("status") != "已确认":
                continue
            if po.get("装车结果") == LOADING_WITHDRAWN or po.get("待交箱数") == 0:
                continue
            carrier_state, carrier_name = self._carrier_of_order(po)
            if carrier_state == "conflict":
                continue
            if carrier_state == "fixed" and carrier_name != carrier:
                continue
            items.append({
                "采购订单": po.get("登记编号"),
                "采购商": po.get("采购商"),
                "药材品种": po.get("药材品种"),
                "订购箱数": ordered,
                "实际已发箱数": _as_int(po.get("实际已发箱数")) or 0,
                "待交箱数": _as_int(po.get("待交箱数")) or ordered,
                "承运单位": carrier_name or "未安排（可选定承运单位）",
                "装车结果": po.get("装车结果") or LOADING_OPEN,
            })
        return {"承运单位": carrier, "items": items, "total": len(items)}

    def list_batches(self) -> dict[str, Any]:
        return {"items": store.rows(BATCH_MODULE), "total": len(store.rows(BATCH_MODULE))}

    def get_batch(self, batch_no: str) -> dict[str, Any] | None:
        return store.find_by_field(BATCH_MODULE, "批装编号", batch_no)

    def receipts_of_order(self, purchase_no: str) -> dict[str, Any]:
        """采购侧查核：凭同车回执核对每一笔实际装车。"""
        po = store.find_by_field("purchase", "登记编号", purchase_no)
        receipts = [
            row for row in store.rows(RECEIPT_MODULE)
            if row.get("采购订单") == purchase_no
        ]
        return {
            "采购订单": purchase_no,
            "订单": po,
            "receipts": receipts,
            "回执合计实交箱数": sum(_as_int(r.get("本次实交箱数")) or 0 for r in receipts),
            "total": len(receipts),
        }

    def active_carrier_order(self, batch_no: str) -> dict[str, Any]:
        """核对当前可用哪张承运单：同一批次链路有效承运单只可能有一张。"""
        batch = self.get_batch(batch_no)
        if batch is None:
            return {"批装编号": batch_no, "active": None, "all": []}
        orders = [
            row for row in store.rows(CARRIER_MODULE)
            if row.get("批装编号") == batch_no
        ]
        active = next((row for row in orders if row.get("承运单状态") == CARRIER_ACTIVE), None)
        return {"批装编号": batch_no, "active": active, "all": orders}

    # ---- 批量装车 ------------------------------------------------------------

    def submit_batch(self, payload: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        with store.transaction():
            return self._submit_batch(payload)

    def _submit_batch(self, payload: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        carrier = (payload.get("承运单位") or "").strip()
        vehicle_no = (payload.get("车牌号") or "").strip()
        lines_in = payload.get("lines") or []
        if not carrier:
            return None, ["承运单位为必填项"]
        if not vehicle_no:
            return None, ["车牌号为必填项"]
        if not isinstance(lines_in, list) or not lines_in:
            return None, ["至少选择一条待装采购订单"]

        errors: list[str] = []
        normalized: list[dict[str, int | str]] = []
        seen: set[str] = set()
        for raw in lines_in:
            purchase_no = str((raw or {}).get("采购订单") or "").strip()
            boxes = _as_int((raw or {}).get("现场实交箱数"))
            if not purchase_no:
                errors.append("存在未指定采购订单的装车行")
                continue
            if purchase_no in seen:
                errors.append(f"采购订单 {purchase_no} 在同一次批装中重复出现")
                continue
            seen.add(purchase_no)
            po = store.find_by_field("purchase", "登记编号", purchase_no)
            if po is None:
                errors.append(f"采购订单 {purchase_no} 不存在")
                continue
            if boxes is None:
                errors.append(f"采购订单 {purchase_no} 的现场实交箱数必须是非负整数")
                continue
            carrier_state, fixed_carrier = self._carrier_of_order(po)
            if carrier_state == "conflict":
                errors.append(
                    f"采购订单 {purchase_no} 存在多张不同承运单位的发运安排，需先厘清后再装车"
                )
            elif carrier_state == "fixed" and fixed_carrier != carrier:
                errors.append(
                    f"采购订单 {purchase_no} 的承运单位为 {fixed_carrier}，"
                    f"不能由 {carrier} 同车批装"
                )
            normalized.append({"采购订单": purchase_no, "现场实交箱数": boxes, "_po_id": po["id"]})
        if errors:
            return None, errors

        batches = store.rows(BATCH_MODULE)
        batch_no = f"LOAD-{date.today():%Y%m%d}-{len(batches) + 1:03d}"
        today = date.today().isoformat()
        # 先开有效承运单，再开回执：每张回执都能追溯到库管据以交货的承运单。
        carrier_order = self._issue_carrier_order(
            batch_no, carrier, vehicle_no, today,
            kind=CARRIER_ORIGINAL, source_batch=batch_no,
        )
        lines: list[dict[str, Any]] = []
        receipts: list[dict[str, Any]] = []
        warnings: list[str] = []
        any_loaded = False

        for item in normalized:
            po = store.find("purchase", item["_po_id"])  # type: ignore[arg-type]
            purchase_no = str(item["采购订单"])
            ordered = _as_int(po.get("订购箱数")) or 0
            already = _as_int(po.get("实际已发箱数")) or 0
            requested = int(item["现场实交箱数"])
            withdrawn = po.get("装车结果") == LOADING_WITHDRAWN or po.get("status") == "已撤回"

            accepted = 0
            line_status = LINE_PENDING
            note = ""
            if withdrawn:
                # 撤回生效后未实交的箱不能算履约，整车确认与撤回冲突时跳过该单。
                line_status = LINE_BLOCKED
                note = "采购已撤回后续交付，本次实交箱不计履约"
                if requested:
                    warnings.append(
                        f"采购订单 {purchase_no} 已撤回后续交付，申报的 {requested} 箱不予装车"
                    )
            else:
                capacity = ordered - already
                accepted = min(requested, capacity)
                if requested > capacity:
                    warnings.append(
                        f"采购订单 {purchase_no} 仅余待交 {capacity} 箱，"
                        f"申报 {requested} 箱已按 {capacity} 箱受理"
                    )
                if accepted:
                    any_loaded = True
                    receipt = self._append_receipt(
                        batch_no, carrier, vehicle_no, po, accepted, today,
                        carrier_order_no=carrier_order["承运单编号"],
                    )
                    receipts.append(receipt)
                    self._consume_receipt(po, accepted, ordered)
                already_after = _as_int(po.get("实际已发箱数")) or 0
                line_status = (
                    LINE_FULL if already_after >= ordered
                    else LINE_PARTIAL if already_after > 0
                    else LINE_PENDING
                )

            lines.append({
                "采购订单": purchase_no,
                "订购箱数": ordered,
                "本次申报箱数": requested,
                "本次实交箱数": accepted,
                "累计实交箱数": _as_int(po.get("实际已发箱数")) or 0,
                "待交箱数": _as_int(po.get("待交箱数")) or 0,
                "装车结果": line_status,
                "备注": note,
            })

        batch = {
            "id": len(batches) + 1,
            "批装编号": batch_no,
            "承运单位": carrier,
            "车牌号": vehicle_no,
            "装车日期": today,
            "status": BATCH_CONFIRMED,
            "pending": False,
            "abnormal": bool(warnings),
            "lines": lines,
            "承运单编号": carrier_order["承运单编号"],
            "有效承运单编号": carrier_order["承运单编号"],
            "来源批装编号": None,
            "warnings": warnings,
            "有无实交": any_loaded,
        }
        batches.append(batch)
        return self._batch_response(batch, receipts, warnings), []

    def resubmit_batch(self, batch_no: str, lines_in: Any) -> tuple[dict[str, Any] | None, list[str]]:
        """重提整车：按已确认实交数幂等对账，只补记新增箱数。"""
        with store.transaction():
            return self._resubmit_batch(batch_no, lines_in)

    def _resubmit_batch(
        self, batch_no: str, lines_in: Any,
    ) -> tuple[dict[str, Any] | None, list[str]]:
        batch = self.get_batch(batch_no)
        if batch is None:
            return None, [f"批装单 {batch_no} 不存在"]
        if not isinstance(lines_in, list) or not lines_in:
            return None, ["重提内容至少包含一条装车行"]

        by_order = {str(row.get("采购订单")): row for row in lines_in}
        errors: list[str] = []
        for purchase_no in by_order:
            if store.find_by_field("purchase", "登记编号", purchase_no) is None:
                errors.append(f"采购订单 {purchase_no} 不存在")
        unknown = set(by_order) - {line["采购订单"] for line in batch["lines"]}
        for purchase_no in sorted(unknown):
            errors.append(f"采购订单 {purchase_no} 不属于批装单 {batch_no}，不能借重提混入")
        if errors:
            return None, errors

        today = date.today().isoformat()
        new_receipts: list[dict[str, Any]] = []
        warnings = list(batch.get("warnings") or [])
        any_loaded = bool(batch.get("有无实交"))
        active_view = self.active_carrier_order(batch_no)
        active_trip_no = active_view["active"]["承运单编号"] if active_view["active"] else None

        for line in batch["lines"]:
            purchase_no = line["采购订单"]
            po = store.find_by_field("purchase", "登记编号", purchase_no)
            ordered = _as_int(po.get("订购箱数")) or 0
            already = _as_int(po.get("实际已发箱数")) or 0
            requested = _as_int(by_order.get(purchase_no, {}).get("现场实交箱数"))
            if requested is None:
                continue

            withdrawn = po.get("装车结果") == LOADING_WITHDRAWN or po.get("status") == "已撤回"
            if withdrawn:
                line["装车结果"] = LINE_BLOCKED
                line["备注"] = "采购已撤回后续交付，重提箱数不计履约"
                if requested > line.get("本次申报箱数", 0):
                    warnings.append(
                        f"采购订单 {purchase_no} 已撤回后续交付，重提的 {requested} 箱不予装车"
                    )
                line["本次申报箱数"] = max(line.get("本次申报箱数", 0), requested)
                line["累计实交箱数"] = already
                line["待交箱数"] = _as_int(po.get("待交箱数")) or 0
                continue

            if requested < already:
                errors.append(
                    f"采购订单 {purchase_no} 已实交 {already} 箱，"
                    f"重提 {requested} 箱少于已确认实交数，不能冲销回执"
                )
                continue
            delta = requested - already
            line["本次申报箱数"] = requested
            if delta > 0:
                # 原车承运单已被接续车失效后，不能再在原车上领这批货。
                if active_trip_no is None:
                    errors.append(
                        f"批装单 {batch_no} 的承运单已失效（接续车已承接），"
                        f"采购订单 {purchase_no} 新增 {delta} 箱不能再装原车，请走接续装车"
                    )
                    continue
                receipt = self._append_receipt(
                    batch_no, batch["承运单位"], batch["车牌号"], po, delta, today,
                    carrier_order_no=active_trip_no,
                )
                new_receipts.append(receipt)
                self._consume_receipt(po, delta, ordered)
                any_loaded = True
            line["本次实交箱数"] = requested
            line["累计实交箱数"] = _as_int(po.get("实际已发箱数")) or 0
            line["待交箱数"] = _as_int(po.get("待交箱数")) or 0
            line["装车结果"] = (
                LINE_FULL if line["累计实交箱数"] >= ordered
                else LINE_PARTIAL if line["累计实交箱数"] > 0
                else LINE_PENDING
            )

        if errors:
            return None, errors
        batch["warnings"] = warnings
        batch["有无实交"] = any_loaded
        batch["abnormal"] = bool(warnings)
        return self._batch_response(batch, new_receipts, warnings, resubmitted=True), []

    def create_followup_batch(
        self, source_batch_no: str, vehicle_no: str,
    ) -> tuple[dict[str, Any] | None, list[str]]:
        """同车队下一辆空位车承接：原批装办理结果带出，生成接续批装与接续承运单。"""
        with store.transaction():
            return self._create_followup_batch(source_batch_no, vehicle_no)

    def _create_followup_batch(
        self, source_batch_no: str, vehicle_no: str,
    ) -> tuple[dict[str, Any] | None, list[str]]:
        source = self.get_batch(source_batch_no)
        if source is None:
            return None, [f"批装单 {source_batch_no} 不存在"]
        vehicle_no = (vehicle_no or "").strip()
        if not vehicle_no:
            return None, ["接续车牌号为必填项"]
        if vehicle_no == source.get("车牌号"):
            return None, ["接续车必须是同车队另一辆空位车，车牌号不能与原车相同"]
        # 同一来源批装只能授权一次接续：防止两张接续承运单同时有效。
        existing = next(
            (row for row in store.rows(BATCH_MODULE)
             if row.get("来源批装编号") == source_batch_no),
            None,
        )
        if existing is not None:
            return None, [
                f"批装单 {source_batch_no} 已由接续车 {existing['车牌号']}"
                f"（{existing['批装编号']}）承接，不能重复授权"
            ]

        today = date.today().isoformat()
        follow_lines: list[dict[str, Any]] = []
        for line in source["lines"]:
            po = store.find_by_field("purchase", "登记编号", line["采购订单"])
            ordered = _as_int(po.get("订购箱数")) or 0
            delivered = _as_int(po.get("实际已发箱数")) or 0
            pending = _as_int(po.get("待交箱数")) or 0
            withdrawn = po.get("装车结果") == LOADING_WITHDRAWN or po.get("status") == "已撤回"
            follow_lines.append({
                "采购订单": line["采购订单"],
                "订购箱数": ordered,
                "本次申报箱数": 0,
                "本次实交箱数": 0,
                "累计实交箱数": delivered,
                "待交箱数": pending,
                "装车结果": LINE_BLOCKED if withdrawn else line["装车结果"],
                "备注": "接续车承接，尚未再次装车" if not withdrawn else "采购已撤回后续交付",
            })

        batches = store.rows(BATCH_MODULE)
        batch_no = f"LOAD-{date.today():%Y%m%d}-{len(batches) + 1:03d}"
        carrier_order = self._issue_carrier_order(
            batch_no, source["承运单位"], vehicle_no, today,
            kind=CARRIER_FOLLOWUP, source_batch=source_batch_no,
        )
        batch = {
            "id": len(batches) + 1,
            "批装编号": batch_no,
            "承运单位": source["承运单位"],
            "车牌号": vehicle_no,
            "装车日期": today,
            "status": BATCH_OPEN,
            "pending": True,
            "abnormal": False,
            "lines": follow_lines,
            "承运单编号": carrier_order["承运单编号"],
            "有效承运单编号": carrier_order["承运单编号"],
            "来源批装编号": source_batch_no,
            "warnings": [],
            "有无实交": False,
        }
        batches.append(batch)
        return batch, []

    def followup_load(
        self, batch_no: str, purchase_no: str, boxes: Any,
    ) -> tuple[dict[str, Any] | None, list[str]]:
        """车队从原批装办理 B 的下一次实际装车：库管凭当前有效承运单交货。"""
        with store.transaction():
            return self._followup_load(batch_no, purchase_no, boxes)

    def _followup_load(
        self, batch_no: str, purchase_no: str, boxes: Any,
    ) -> tuple[dict[str, Any] | None, list[str]]:
        batch = self.get_batch(batch_no)
        if batch is None:
            return None, [f"批装单 {batch_no} 不存在"]
        po = store.find_by_field("purchase", "登记编号", purchase_no)
        if po is None:
            return None, [f"采购订单 {purchase_no} 不存在"]
        line = next((row for row in batch["lines"] if row["采购订单"] == purchase_no), None)
        if line is None:
            return None, [f"采购订单 {purchase_no} 不在批装单 {batch_no} 的接续办理范围内"]
        amount = _as_int(boxes)
        if amount is None or amount <= 0:
            return None, ["本次实交箱数必须是大于 0 的整数"]

        carrier_view = self.active_carrier_order(batch_no)
        active = carrier_view["active"]
        if active is None:
            return None, [f"批装单 {batch_no} 没有有效承运单，库管不能交货"]
        if po.get("装车结果") == LOADING_WITHDRAWN or po.get("status") == "已撤回":
            return None, [f"采购订单 {purchase_no} 已撤回后续交付，未实交箱不能再装车"]

        ordered = _as_int(po.get("订购箱数")) or 0
        already = _as_int(po.get("实际已发箱数")) or 0
        capacity = ordered - already
        if amount > capacity:
            return None, [
                f"采购订单 {purchase_no} 仅余待交 {capacity} 箱，不能一次实交 {amount} 箱"
            ]

        today = date.today().isoformat()
        receipt = self._append_receipt(
            batch_no, batch["承运单位"], batch["车牌号"], po, amount, today,
            carrier_order_no=active["承运单编号"],
        )
        self._consume_receipt(po, amount, ordered)
        line["本次申报箱数"] = amount
        line["本次实交箱数"] = amount
        line["累计实交箱数"] = _as_int(po.get("实际已发箱数")) or 0
        line["待交箱数"] = _as_int(po.get("待交箱数")) or 0
        line["装车结果"] = (
            LINE_FULL if line["累计实交箱数"] >= ordered
            else LINE_PARTIAL if line["累计实交箱数"] > 0
            else LINE_PENDING
        )
        line["备注"] = f"库管凭有效承运单 {active['承运单编号']} 交货"
        batch["有无实交"] = True
        if all(row["待交箱数"] == 0 or row["装车结果"] == LINE_BLOCKED for row in batch["lines"]):
            batch["status"] = BATCH_CONFIRMED
            batch["pending"] = False
        return {"batch": batch, "receipt": receipt, "active_carrier_order": active}, []

    # ---- 内部不变量 ----------------------------------------------------------

    def _carrier_of_order(self, po: dict[str, Any]) -> tuple[str, str | None]:
        """返回订单的承运安排状态：

        - ("fixed", 承运单位)：已有唯一承运单位，只能由该单位装车；
        - ("open", None)：尚无发运安排，可由任意承运单位承接；
        - ("conflict", None)：存在多张不同承运单位的发运单，需先人工厘清。
        """
        shipments = [
            row for row in store.rows("shipment")
            if row.get("关联订单") == po.get("登记编号")
        ]
        names = {row.get("承运单位") for row in shipments if row.get("承运单位")}
        if not names:
            return "open", None
        if len(names) == 1:
            return "fixed", next(iter(names))
        return "conflict", None

    def _append_receipt(
        self, batch_no: str, carrier: str, vehicle_no: str,
        po: dict[str, Any], boxes: int, today: str,
        carrier_order_no: str | None = None,
    ) -> dict[str, Any]:
        rows = store.rows(RECEIPT_MODULE)
        receipt_no = f"RCPT-{len(rows) + 1:04d}"
        receipt = {
            "id": len(rows) + 1,
            "回执编号": receipt_no,
            "批装编号": batch_no,
            "采购订单": po.get("登记编号"),
            "采购商": po.get("采购商"),
            "承运单位": carrier,
            "车牌号": vehicle_no,
            "本次实交箱数": boxes,
            "装车日期": today,
            "承运单编号": carrier_order_no,
            "回执状态": "有效",
        }
        rows.append(receipt)
        return receipt

    def _consume_receipt(self, po: dict[str, Any], boxes: int, ordered: int) -> None:
        """采购订单消费同车装车回执：分别记实际已发和待交。"""
        delivered = (_as_int(po.get("实际已发箱数")) or 0) + boxes
        po["实际已发箱数"] = delivered
        po["待交箱数"] = max(ordered - delivered, 0)
        if delivered >= ordered:
            po["装车结果"] = LOADING_FULL
        elif delivered > 0:
            po["装车结果"] = LOADING_PARTIAL
        else:
            po["装车结果"] = LOADING_OPEN

    def _issue_carrier_order(
        self, batch_no: str, carrier: str, vehicle_no: str, today: str,
        *, kind: str, source_batch: str | None,
    ) -> dict[str, Any]:
        """同一批次链路只保留一张有效承运单：先旧单失效再开新单。"""
        rows = store.rows(CARRIER_MODULE)
        for row in rows:
            if row.get("批装编号") == batch_no and row.get("承运单状态") == CARRIER_ACTIVE:
                row["承运单状态"] = CARRIER_VOID
                row["失效原因"] = f"由 {kind} 承接，同批次只允许一张有效承运单"
        # 接续车同时使原车（来源批装）承运单失效，原车与接续车不能同时领这批。
        if source_batch and source_batch != batch_no:
            for row in rows:
                if (
                    row.get("批装编号") == source_batch
                    and row.get("承运单状态") == CARRIER_ACTIVE
                ):
                    row["承运单状态"] = CARRIER_VOID
                    row["失效原因"] = f"接续车 {vehicle_no} 承接，原车不得再领这批货"
        order_no = f"TRIP-{len(rows) + 1:04d}"
        order = {
            "id": len(rows) + 1,
            "承运单编号": order_no,
            "批装编号": batch_no,
            "来源批装编号": source_batch if source_batch != batch_no else None,
            "承运单位": carrier,
            "车牌号": vehicle_no,
            "承运单类型": kind,
            "承运单状态": CARRIER_ACTIVE,
            "装车日期": today,
            "失效原因": None,
        }
        rows.append(order)
        return order

    def _batch_response(
        self, batch: dict[str, Any], receipts: list[dict[str, Any]],
        warnings: list[str], *, resubmitted: bool = False,
    ) -> dict[str, Any]:
        # 响应按采购登记编号逐条给出，调用方无法把一笔订单的箱记到另一笔。
        per_order = {
            line["采购订单"]: {
                "本次实交箱数": line["本次实交箱数"],
                "累计实交箱数": line["累计实交箱数"],
                "待交箱数": line["待交箱数"],
                "装车结果": line["装车结果"],
            }
            for line in batch["lines"]
        }
        return {
            "批装单": batch,
            "本次回执": receipts,
            "按采购逐条结果": per_order,
            "warnings": warnings,
            "幂等重提": resubmitted,
        }


loading_service = LoadingService()
