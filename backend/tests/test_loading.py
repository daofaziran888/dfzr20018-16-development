"""同车批量装车场景测试：覆盖 A/B 两单同车、撤回冲突、幂等重提、接续车等不变量。

直接在领域服务层验证业务判断（本项目约定状态流转只允许在 services 层），
每个用例使用独立的临时 sqlite 数据库。

运行：WORKBENCH_DB 指向临时库，python -m unittest discover -s tests -v
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="loading-tests-"))
os.environ["WORKBENCH_DB"] = str(_TMP / "workbench.sqlite3")

from app.services.loading import (  # noqa: E402
    CARRIER_ACTIVE,
    CARRIER_VOID,
    LINE_BLOCKED,
    LINE_FULL,
    LINE_PARTIAL,
    loading_service,
)
from app.services.purchase import (  # noqa: E402
    LOADING_FULL,
    LOADING_PARTIAL,
    LOADING_WITHDRAWN,
    PurchaseService,
)
from app.store import store  # noqa: E402

CARRIER = "顺丰医药冷链物流"
A_ORDER = "PURC-010"  # 12 箱
B_ORDER = "PURC-011"  # 8 箱


def fresh_db() -> None:
    """每个用例重置为种子数据。"""
    db_path = Path(os.environ["WORKBENCH_DB"])
    if db_path.exists():
        db_path.unlink()
    store.__init__()


def find_purchase(no: str) -> dict:
    return store.find_by_field("purchase", "登记编号", no)


def po_id(no: str) -> int:
    return find_purchase(no)["id"]


class PendingSelectionTest(unittest.TestCase):
    def setUp(self) -> None:
        fresh_db()

    def test_filter_by_carrier_only_matches_its_orders(self) -> None:
        result = loading_service.pending_orders(CARRIER)
        numbers = {item["采购订单"] for item in result["items"]}
        self.assertIn(A_ORDER, numbers)
        self.assertIn(B_ORDER, numbers)
        # 德邦物流的订单不能出现在顺丰的待装入口里。
        self.assertNotIn("PURC-002", numbers)

    def test_other_carrier_sees_only_its_own(self) -> None:
        result = loading_service.pending_orders("德邦物流")
        numbers = {item["采购订单"] for item in result["items"]}
        self.assertEqual(numbers, {"PURC-002"})

    def test_withdrawn_and_full_orders_disappear(self) -> None:
        purchase_service = PurchaseService()
        purchase_service.run_action(po_id(A_ORDER), "撤回后续交付")
        result = loading_service.pending_orders(CARRIER)
        numbers = {item["采购订单"] for item in result["items"]}
        self.assertNotIn(A_ORDER, numbers)
        self.assertIn(B_ORDER, numbers)


class BatchLoadingTest(unittest.TestCase):
    def setUp(self) -> None:
        fresh_db()

    def _submit(self, a_boxes: int, b_boxes: int):
        return loading_service.submit_batch({
            "承运单位": CARRIER,
            "车牌号": "甘A·12345",
            "lines": [
                {"采购订单": A_ORDER, "现场实交箱数": a_boxes},
                {"采购订单": B_ORDER, "现场实交箱数": b_boxes},
            ],
        })

    def test_batch_submit_credits_each_purchase_separately(self) -> None:
        result, errors = self._submit(4, 0)
        self.assertEqual(errors, [])
        self.assertTrue(result["幂等重提"] is False)

        a = find_purchase(A_ORDER)
        b = find_purchase(B_ORDER)
        # A 已交前 4 箱；B 尚未搬上车，8 箱不能算到 A。
        self.assertEqual(a["实际已发箱数"], 4)
        self.assertEqual(a["待交箱数"], 8)
        self.assertEqual(a["装车结果"], LOADING_PARTIAL)
        self.assertEqual(b["实际已发箱数"], 0)
        self.assertEqual(b["待交箱数"], 8)

        per_order = result["按采购逐条结果"]
        self.assertEqual(per_order[A_ORDER]["本次实交箱数"], 4)
        self.assertEqual(per_order[B_ORDER]["本次实交箱数"], 0)
        self.assertEqual(per_order[A_ORDER]["累计实交箱数"], 4)
        self.assertEqual(per_order[B_ORDER]["累计实交箱数"], 0)

        # 回执按采购逐条开具，B 单零箱不开回执。
        a_receipts = loading_service.receipts_of_order(A_ORDER)
        b_receipts = loading_service.receipts_of_order(B_ORDER)
        self.assertEqual(a_receipts["total"], 1)
        self.assertEqual(a_receipts["回执合计实交箱数"], 4)
        self.assertEqual(b_receipts["total"], 0)
        # 首张回执即可追溯到库管据以交货的有效承运单。
        self.assertEqual(
            a_receipts["receipts"][0]["承运单编号"],
            result["批装单"]["有效承运单编号"],
        )

    def test_receipts_are_verifiable_and_sum_to_actual_dispatched(self) -> None:
        result, _ = self._submit(4, 3)
        batch_no = result["批装单"]["批装编号"]
        for no, expected in ((A_ORDER, 4), (B_ORDER, 3)):
            view = loading_service.receipts_of_order(no)
            self.assertEqual(view["回执合计实交箱数"], expected)
            for receipt in view["receipts"]:
                self.assertEqual(receipt["批装编号"], batch_no)
                self.assertEqual(receipt["回执状态"], "有效")

    def test_validate_carrier_mismatch_and_bad_numbers(self) -> None:
        _, errors = loading_service.submit_batch({
            "承运单位": "德邦物流",
            "车牌号": "甘B·99999",
            "lines": [{"采购订单": A_ORDER, "现场实交箱数": 4}],
        })
        self.assertTrue(any("承运单位" in msg for msg in errors))

        _, errors = loading_service.submit_batch({
            "承运单位": CARRIER,
            "车牌号": "甘A·12345",
            "lines": [{"采购订单": A_ORDER, "现场实交箱数": -1}],
        })
        self.assertTrue(errors)

        _, errors = loading_service.submit_batch({
            "承运单位": CARRIER,
            "车牌号": "甘A·12345",
            "lines": [
                {"采购订单": A_ORDER, "现场实交箱数": 1},
                {"采购订单": A_ORDER, "现场实交箱数": 2},
            ],
        })
        self.assertTrue(any("重复" in msg for msg in errors))

    def test_cannot_load_more_than_remaining_boxes(self) -> None:
        result, errors = self._submit(20, 0)  # A 只有 12 箱
        self.assertEqual(errors, [])
        self.assertTrue(any("仅余待交 12 箱" in msg for msg in result["warnings"]))
        self.assertEqual(find_purchase(A_ORDER)["实际已发箱数"], 12)
        self.assertEqual(find_purchase(A_ORDER)["装车结果"], LOADING_FULL)


class ResubmitIdempotencyTest(unittest.TestCase):
    def setUp(self) -> None:
        fresh_db()

    def test_resubmit_does_not_double_count_first_four_boxes(self) -> None:
        first, _ = loading_service.submit_batch({
            "承运单位": CARRIER,
            "车牌号": "甘A·12345",
            "lines": [
                {"采购订单": A_ORDER, "现场实交箱数": 4},
                {"采购订单": B_ORDER, "现场实交箱数": 0},
            ],
        })
        batch_no = first["批装单"]["批装编号"]

        # 重提整车：A 仍报 4 箱（已实交，不补开回执），B 报 8 箱（新增）。
        second, errors = loading_service.resubmit_batch(batch_no, [
            {"采购订单": A_ORDER, "现场实交箱数": 4},
            {"采购订单": B_ORDER, "现场实交箱数": 8},
        ])
        self.assertEqual(errors, [])
        self.assertTrue(second["幂等重提"])

        a = find_purchase(A_ORDER)
        b = find_purchase(B_ORDER)
        self.assertEqual(a["实际已发箱数"], 4)       # 最先交的 4 箱没有再记一次
        self.assertEqual(b["实际已发箱数"], 8)
        self.assertEqual(b["装车结果"], LOADING_FULL)

        a_view = loading_service.receipts_of_order(A_ORDER)
        b_view = loading_service.receipts_of_order(B_ORDER)
        self.assertEqual(a_view["total"], 1)         # A 仍只有第一张回执
        self.assertEqual(a_view["回执合计实交箱数"], 4)
        self.assertEqual(b_view["total"], 1)
        self.assertEqual(b_view["回执合计实交箱数"], 8)

        per_order = second["按采购逐条结果"]
        self.assertEqual(per_order[A_ORDER]["本次实交箱数"], 4)
        self.assertEqual(per_order[B_ORDER]["本次实交箱数"], 8)

    def test_resubmit_rejects_unknown_order_and_cannot_reverse_receipts(self) -> None:
        first, _ = loading_service.submit_batch({
            "承运单位": CARRIER,
            "车牌号": "甘A·12345",
            "lines": [{"采购订单": A_ORDER, "现场实交箱数": 4}],
        })
        batch_no = first["批装单"]["批装编号"]

        _, errors = loading_service.resubmit_batch(batch_no, [
            {"采购订单": "PURC-002", "现场实交箱数": 1},
        ])
        self.assertTrue(any("不属于批装单" in msg for msg in errors))

        _, errors = loading_service.resubmit_batch(batch_no, [
            {"采购订单": A_ORDER, "现场实交箱数": 2},
        ])
        self.assertTrue(any("少于已确认实交数" in msg for msg in errors))
        # 失败后原账不变。
        self.assertEqual(find_purchase(A_ORDER)["实际已发箱数"], 4)


class WithdrawalConflictTest(unittest.TestCase):
    def setUp(self) -> None:
        fresh_db()
        self.purchase_service = PurchaseService()

    def test_withdrawal_freezes_undelivered_boxes_but_keeps_b_open(self) -> None:
        first, _ = loading_service.submit_batch({
            "承运单位": CARRIER,
            "车牌号": "甘A·12345",
            "lines": [
                {"采购订单": A_ORDER, "现场实交箱数": 4},
                {"采购订单": B_ORDER, "现场实交箱数": 0},
            ],
        })
        batch_no = first["批装单"]["批装编号"]

        # 采购撤回 A 的后续交付。
        entry, message = self.purchase_service.run_action(po_id(A_ORDER), "撤回后续交付")
        self.assertIsNotNone(entry)
        self.assertIn("已实交 4 箱保留", message)

        a = find_purchase(A_ORDER)
        self.assertEqual(a["实际已发箱数"], 4)   # 已实交继续算履约
        self.assertEqual(a["待交箱数"], 0)       # 未实交的 8 箱不计履约
        self.assertEqual(a["装车结果"], LOADING_PARTIAL)
        self.assertEqual(a["status"], "已撤回")

        b = find_purchase(B_ORDER)
        self.assertEqual(b["待交箱数"], 8)       # B 留有继续安排交付的办理结果
        self.assertNotEqual(b["装车结果"], LOADING_WITHDRAWN)

        # 重提整车与撤回发生冲突：A 的申报箱被冻结，B 尚未搬上车、留待接续车安排。
        second, errors = loading_service.resubmit_batch(batch_no, [
            {"采购订单": A_ORDER, "现场实交箱数": 12},
            {"采购订单": B_ORDER, "现场实交箱数": 0},
        ])
        self.assertEqual(errors, [])
        a_line = next(line for line in second["批装单"]["lines"] if line["采购订单"] == A_ORDER)
        b_line = next(line for line in second["批装单"]["lines"] if line["采购订单"] == B_ORDER)
        self.assertEqual(a_line["装车结果"], LINE_BLOCKED)
        self.assertEqual(a_line["本次实交箱数"], 4)
        self.assertEqual(a_line["待交箱数"], 0)  # 撤回后批装行同步订单最新待交
        self.assertEqual(b_line["本次实交箱数"], 0)
        self.assertEqual(b_line["待交箱数"], 8)  # B 留有继续安排交付的办理结果

        a = find_purchase(A_ORDER)
        b = find_purchase(B_ORDER)
        self.assertEqual(a["实际已发箱数"], 4)
        self.assertEqual(b["实际已发箱数"], 0)
        self.assertTrue(any("已撤回后续交付" in w for w in second["warnings"]))

    def test_cannot_load_against_withdrawn_order_in_new_batch(self) -> None:
        self.purchase_service.run_action(po_id(A_ORDER), "撤回后续交付")
        result, _ = loading_service.submit_batch({
            "承运单位": CARRIER,
            "车牌号": "甘A·12345",
            "lines": [
                {"采购订单": A_ORDER, "现场实交箱数": 5},
                {"采购订单": B_ORDER, "现场实交箱数": 8},
            ],
        })
        a_line = next(line for line in result["批装单"]["lines"] if line["采购订单"] == A_ORDER)
        self.assertEqual(a_line["装车结果"], LINE_BLOCKED)
        self.assertEqual(a_line["本次实交箱数"], 0)
        self.assertEqual(find_purchase(A_ORDER)["实际已发箱数"], 0)
        self.assertEqual(find_purchase(B_ORDER)["实际已发箱数"], 8)


class FollowupVehicleTest(unittest.TestCase):
    def setUp(self) -> None:
        fresh_db()

    def test_only_one_valid_carrier_order_and_followup_takes_over_b(self) -> None:
        first, _ = loading_service.submit_batch({
            "承运单位": CARRIER,
            "车牌号": "甘A·12345",
            "lines": [
                {"采购订单": A_ORDER, "现场实交箱数": 4},
                {"采购订单": B_ORDER, "现场实交箱数": 0},
            ],
        })
        source_no = first["批装单"]["批装编号"]
        original_trip = first["批装单"]["有效承运单编号"]

        # 同车队下一辆空位车承接 B。
        followup, errors = loading_service.create_followup_batch(source_no, "甘A·67890")
        self.assertEqual(errors, [])
        followup_no = followup["批装编号"]
        followup_trip = followup["有效承运单编号"]
        self.assertNotEqual(original_trip, followup_trip)

        # 原车与接续车不能同时领这批：原承运单已失效，有效承运单只有一张。
        source_view = loading_service.active_carrier_order(source_no)
        followup_view = loading_service.active_carrier_order(followup_no)
        self.assertIsNone(source_view["active"])
        self.assertTrue(all(r["承运单状态"] == CARRIER_VOID for r in source_view["all"]))
        self.assertEqual(followup_view["active"]["承运单编号"], followup_trip)
        self.assertEqual(followup_view["active"]["承运单状态"], CARRIER_ACTIVE)
        active_count = sum(
            1 for row in store.rows("carrier_order") if row["承运单状态"] == CARRIER_ACTIVE
        )
        self.assertEqual(active_count, 1)

        # 接续批装带出了原办理结果：A 已交 4 箱、B 仍待交 8 箱。
        b_line = next(line for line in followup["lines"] if line["采购订单"] == B_ORDER)
        self.assertEqual(b_line["待交箱数"], 8)
        self.assertEqual(b_line["累计实交箱数"], 0)

        # 库管凭当前有效承运单交 B 的 8 箱。
        loaded, errors = loading_service.followup_load(followup_no, B_ORDER, 8)
        self.assertEqual(errors, [])
        self.assertEqual(loaded["active_carrier_order"]["承运单编号"], followup_trip)
        self.assertEqual(loaded["receipt"]["本次实交箱数"], 8)
        b = find_purchase(B_ORDER)
        self.assertEqual(b["实际已发箱数"], 8)
        self.assertEqual(b["待交箱数"], 0)
        self.assertEqual(b["装车结果"], LOADING_FULL)

        # B 的回执可查核，且挂在接续批装上。
        b_view = loading_service.receipts_of_order(B_ORDER)
        self.assertEqual(b_view["回执合计实交箱数"], 8)
        self.assertEqual(b_view["receipts"][0]["批装编号"], followup_no)

    def test_followup_rejects_same_vehicle_and_over_capacity(self) -> None:
        first, _ = loading_service.submit_batch({
            "承运单位": CARRIER,
            "车牌号": "甘A·12345",
            "lines": [{"采购订单": B_ORDER, "现场实交箱数": 0}],
        })
        source_no = first["批装单"]["批装编号"]
        _, errors = loading_service.create_followup_batch(source_no, "甘A·12345")
        self.assertTrue(any("车牌号不能与原车相同" in msg for msg in errors))

        followup, _ = loading_service.create_followup_batch(source_no, "甘A·67890")
        followup_no = followup["批装编号"]

        # 同一原车不能重复授权第二辆接续车（防止两张有效承运单并存）。
        _, errors = loading_service.create_followup_batch(source_no, "甘A·00001")
        self.assertTrue(any("不能重复授权" in msg for msg in errors))
        chain_orders = [
            row for row in store.rows("carrier_order")
            if row.get("批装编号") in (source_no, followup_no)
            or row.get("来源批装编号") == source_no
        ]
        self.assertEqual(
            sum(1 for row in chain_orders if row["承运单状态"] == CARRIER_ACTIVE), 1
        )

        _, errors = loading_service.followup_load(followup_no, B_ORDER, 9)  # B 只有 8 箱
        self.assertTrue(any("仅余待交 8 箱" in msg for msg in errors))
        # 原车承运单已失效后，拿原批装再装车应被拒绝。
        _, errors = loading_service.followup_load(source_no, B_ORDER, 8)
        self.assertTrue(any("没有有效承运单" in msg for msg in errors))

    def test_resubmit_with_new_boxes_blocked_after_carrier_voided(self) -> None:
        first, _ = loading_service.submit_batch({
            "承运单位": CARRIER,
            "车牌号": "甘A·12345",
            "lines": [{"采购订单": B_ORDER, "现场实交箱数": 3}],
        })
        source_no = first["批装单"]["批装编号"]
        loading_service.create_followup_batch(source_no, "甘A·67890")

        # 纯幂等重提（无新增箱）仍可对账。
        same, errors = loading_service.resubmit_batch(source_no, [
            {"采购订单": B_ORDER, "现场实交箱数": 3},
        ])
        self.assertEqual(errors, [])
        self.assertEqual(find_purchase(B_ORDER)["实际已发箱数"], 3)
        self.assertEqual(len(same["本次回执"]), 0)

        # 想借重提在失效的原车上再装 2 箱，必须被拦截。
        _, errors = loading_service.resubmit_batch(source_no, [
            {"采购订单": B_ORDER, "现场实交箱数": 5},
        ])
        self.assertTrue(any("承运单已失效" in msg for msg in errors))
        # 拦截后账目不动，原车没有产生新回执。
        self.assertEqual(find_purchase(B_ORDER)["实际已发箱数"], 3)
        view = loading_service.receipts_of_order(B_ORDER)
        self.assertEqual(view["total"], 1)


class CrossModuleRegressionTest(unittest.TestCase):
    def setUp(self) -> None:
        fresh_db()

    def test_standard_resource_actions_still_work(self) -> None:
        # 既有 18 模块的登记/动作骨架未受事务改造影响。
        purchase_service = PurchaseService()
        entry, missing = purchase_service.create_entry({
            "采购商": "测试药商",
            "药材品种": "党参片",
            "订购数量": 30,
            "订购箱数": 6,
            "关联仓储批次": "WARE-001",
        })
        self.assertEqual(missing, [])
        self.assertEqual(entry["实际已发箱数"], 0)
        self.assertEqual(entry["待交箱数"], 6)

        action_entry, message = purchase_service.run_action(entry["id"], "撤回后续交付")
        self.assertIsNotNone(action_entry)
        self.assertEqual(action_entry["status"], "已撤回")
        self.assertIn("已实交 0 箱保留", message)

    def test_root_transaction_persists_all_collections_together(self) -> None:
        result, errors = loading_service.submit_batch({
            "承运单位": CARRIER,
            "车牌号": "甘A·12345",
            "lines": [
                {"采购订单": A_ORDER, "现场实交箱数": 4},
                {"采购订单": B_ORDER, "现场实交箱数": 5},
            ],
        })
        self.assertEqual(errors, [])
        # 脱离事务重新连接读取：四个集合都已落库。
        self.assertEqual(len(store.rows("loading_batch")), 1)
        self.assertEqual(len(store.rows("loading_receipt")), 2)
        self.assertEqual(len(store.rows("carrier_order")), 1)
        self.assertEqual(find_purchase(A_ORDER)["实际已发箱数"], 4)
        self.assertEqual(find_purchase(B_ORDER)["实际已发箱数"], 5)
        self.assertTrue(result["批装单"]["批装编号"])

    def test_overview_keeps_18_business_modules_and_hides_runtime_collections(self) -> None:
        loading_service.submit_batch({
            "承运单位": CARRIER,
            "车牌号": "甘A·12345",
            "lines": [{"采购订单": A_ORDER, "现场实交箱数": 2}],
        })
        overview = store.overview()
        names = [module["name"] for module in overview["modules"]]
        self.assertEqual(len(names), 18)
        for hidden in ("loading_batch", "loading_receipt", "carrier_order"):
            self.assertNotIn(hidden, names)
        self.assertEqual(store.module_names().__len__(), 18)

    def test_shipment_and_purchase_generic_resource_routes_still_function(self) -> None:
        # 通用资源路由在 loading 专用路由之后注册，仍可正常读列表/详情。
        purchase_rows = store.rows("purchase")
        self.assertTrue(any(row["登记编号"] == A_ORDER for row in purchase_rows))
        shipment = store.find_by_field("shipment", "关联订单", A_ORDER)
        self.assertIsNotNone(shipment)
        self.assertEqual(shipment["承运单位"], CARRIER)


if __name__ == "__main__":
    unittest.main(verbosity=2)
