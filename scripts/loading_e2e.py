"""同车批量装车 HTTP 端到端验证脚本（仅依赖标准库）。"""
import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError

BASE = "http://127.0.0.1:8011"


def get(path, params=None):
    url = BASE + path + (("?" + urlencode(params)) if params else "")
    with urlopen(url) as resp:
        return json.loads(resp.read().decode())


def post(path, body):
    req = Request(BASE + path, data=json.dumps(body).encode(),
                  headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urlopen(req) as resp:
            return json.loads(resp.read().decode())
    except HTTPError as e:
        return json.loads(e.read().decode())


pending = get("/api/loading/pending", {"承运单位": "顺丰医药冷链物流"})
print("1. 待装订单:", [i["采购订单"] for i in pending["items"]])
assert "PURC-002" not in [i["采购订单"] for i in pending["items"]]

r1 = post("/api/loading/batches", {
    "承运单位": "顺丰医药冷链物流", "车牌号": "甘A·12345",
    "lines": [{"采购订单": "PURC-010", "现场实交箱数": 4},
              {"采购订单": "PURC-011", "现场实交箱数": 0}],
})
print("2. 批装:", r1["ok"], r1["批装单"]["批装编号"], "承运单", r1["批装单"]["有效承运单编号"])
assert r1["ok"]
assert r1["按采购逐条结果"]["PURC-010"]["本次实交箱数"] == 4
assert r1["按采购逐条结果"]["PURC-011"]["本次实交箱数"] == 0
batch_no = r1["批装单"]["批装编号"]

r2 = post("/api/purchase/10/actions", {"action": "撤回后续交付"})
print("3. 撤回A:", r2["ok"], r2["message"])
assert r2["ok"]

# 重提整车与撤回冲突：A 报 12 被冻结（已交 4 保留、未交 8 不计履约），B 仍留待接续车
r3 = post(f"/api/loading/batches/{batch_no}/resubmit", {
    "lines": [{"采购订单": "PURC-010", "现场实交箱数": 12},
              {"采购订单": "PURC-011", "现场实交箱数": 0}],
})
print("4. 重提:", r3["ok"], r3["message"])
for line in r3["批装单"]["lines"]:
    print("   行:", line["采购订单"], line["装车结果"],
          "实交", line["本次实交箱数"], "待交", line["待交箱数"])
assert r3["ok"]
a_line = next(x for x in r3["批装单"]["lines"] if x["采购订单"] == "PURC-010")
b_line = next(x for x in r3["批装单"]["lines"] if x["采购订单"] == "PURC-011")
assert a_line["装车结果"] == "撤回冻结" and a_line["待交箱数"] == 0
assert b_line["待交箱数"] == 8

r4 = post(f"/api/loading/batches/{batch_no}/followup", {"车牌号": "甘A·67890"})
print("5. 接续:", r4["ok"], r4["批装单"]["批装编号"])
follow_no = r4["批装单"]["批装编号"]
assert r4["ok"]

c1 = get(f"/api/loading/carrier-orders/{batch_no}")
c2 = get(f"/api/loading/carrier-orders/{follow_no}")
print("6. 原车有效单:", c1["active"], "接续有效单:", c2["active"]["承运单编号"])
assert c1["active"] is None and c2["active"]["承运单状态"] == "有效"

r5 = post(f"/api/loading/batches/{follow_no}/followup-load",
          {"采购订单": "PURC-011", "现场实交箱数": 8})
print("7. 接续装车:", r5["ok"], r5["message"])
assert r5["ok"] and r5["active_carrier_order"]["承运单编号"] == c2["active"]["承运单编号"]

rc_a = get("/api/loading/receipts/PURC-010")
rc_b = get("/api/loading/receipts/PURC-011")
print("8. A回执合计:", rc_a["回执合计实交箱数"], "B回执合计:", rc_b["回执合计实交箱数"])
assert rc_a["回执合计实交箱数"] == 4 and rc_b["回执合计实交箱数"] == 8

po_a = get("/api/purchase/10")
po_b = get("/api/purchase/11")
print("9. A台账: 已发", po_a["实际已发箱数"], "待交", po_a["待交箱数"],
      po_a["装车结果"], po_a["status"])
print("   B台账: 已发", po_b["实际已发箱数"], "待交", po_b["待交箱数"], po_b["装车结果"])
assert po_a["实际已发箱数"] == 4 and po_a["待交箱数"] == 0
assert po_b["实际已发箱数"] == 8 and po_b["待交箱数"] == 0

r6 = post("/api/loading/batches", {
    "承运单位": "德邦物流", "车牌号": "甘B·00000",
    "lines": [{"采购订单": "PURC-010", "现场实交箱数": 1}],
})
print("10. 错误承运单位被拒:", r6["ok"], "-", r6["message"][:50])
assert r6["ok"] is False

r7 = post(f"/api/loading/batches/{follow_no}/followup-load",
          {"采购订单": "PURC-010", "现场实交箱数": 1})
print("11. 撤回单接续装车被拒:", r7["ok"], "-", r7["message"][:50])
assert r7["ok"] is False

# 通用资源接口回归：采购列表能读出新箱数字段
pl = get("/api/purchase", {"size": "200"})
cols = pl["items"][0].keys()
print("12. 采购列表含履约字段:", {"订购箱数", "实际已发箱数", "待交箱数", "装车结果"} <= set(cols))
assert {"订购箱数", "实际已发箱数", "待交箱数", "装车结果"} <= set(cols)

print("\n全部 HTTP 端到端断言通过")
