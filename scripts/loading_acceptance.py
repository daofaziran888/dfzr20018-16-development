"""同车批量装车综合验收：完整用户故事 + 全部不变量守卫（仅标准库）。"""
import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError

BASE = "http://127.0.0.1:8011"
A, B = "PURC-010", "PURC-011"
CARRIER = "顺丰医药冷链物流"
passed = []
failed = []


def check(name, cond, detail=""):
    (passed if cond else failed).append(name)
    print(("✓" if cond else "✗"), name, detail)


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


def po(no):
    return get(f"/api/purchase/{'10' if no == A else '11'}")


# 1. 按承运单位多选，且只含本承运单位订单
pending = get("/api/loading/pending", {"承运单位": CARRIER})
nos = {i["采购订单"] for i in pending["items"]}
check("按承运单位多选含 A/B", {A, B} <= nos)
check("不混入其他承运单位订单", "PURC-002" not in nos)

# 2. 同车批装：A 交 4、B 交 0，逐条落账互不串
r = post("/api/loading/batches", {
    "承运单位": CARRIER, "车牌号": "甘A·12345",
    "lines": [{"采购订单": A, "现场实交箱数": 4}, {"采购订单": B, "现场实交箱数": 0}],
})
check("批装提交成功", r["ok"], r.get("message", ""))
batch = r["批装单"]["批装编号"]
check("B 的 0 箱未算到 A", r["按采购逐条结果"][A]["本次实交箱数"] == 4
      and r["按采购逐条结果"][B]["本次实交箱数"] == 0)
check("回执挂有效承运单", r["本次回执"][0]["承运单编号"] == r["批装单"]["有效承运单编号"])
check("A 台账已发4待交8", po(A)["实际已发箱数"] == 4 and po(A)["待交箱数"] == 8)

# 3. 重提整车幂等：A 仍报 4，不重复记账
r2 = post(f"/api/loading/batches/{batch}/resubmit",
          {"lines": [{"采购订单": A, "现场实交箱数": 4}, {"采购订单": B, "现场实交箱数": 0}]})
check("幂等重提不重复计 A 的 4 箱", po(A)["实际已发箱数"] == 4 and len(r2["本次回执"]) == 0)
check("已实交可凭同车回执查核", get(f"/api/loading/receipts/{A}")["回执合计实交箱数"] == 4)

# 4. 采购撤回 A 后续交付，与整车确认冲突
w = post("/api/purchase/10/actions", {"action": "撤回后续交付"})
check("撤回 A 成功且保留已交4箱", w["ok"] and "已实交 4 箱保留" in w["message"])
check("撤回后 A 未交箱不计履约", po(A)["待交箱数"] == 0 and po(A)["实际已发箱数"] == 4)
check("B 仍留有继续交付结果", po(B)["待交箱数"] == 8 and po(B)["实际已发箱数"] == 0)

# 5. 冲突下重提：A 被冻结，B 不受影响
r3 = post(f"/api/loading/batches/{batch}/resubmit",
          {"lines": [{"采购订单": A, "现场实交箱数": 12}, {"采购订单": B, "现场实交箱数": 0}]})
a_line = next(x for x in r3["批装单"]["lines"] if x["采购订单"] == A)
check("冲突重提 A 冻结且待交0", a_line["装车结果"] == "撤回冻结" and a_line["待交箱数"] == 0)

# 6. 接续车承接：原车单失效，仅一张有效承运单
f = post(f"/api/loading/batches/{batch}/followup", {"车牌号": "甘A·67890"})
check("接续车承接成功", f["ok"], f.get("message", ""))
follow = f["批装单"]["批装编号"]
src_view = get(f"/api/loading/carrier-orders/{batch}")
flw_view = get(f"/api/loading/carrier-orders/{follow}")
check("原车承运单失效", src_view["active"] is None
      and all(c["承运单状态"] == "已失效" for c in src_view["all"]))
check("接续承运单唯一有效", flw_view["active"] is not None
      and flw_view["active"]["承运单类型"] == "接续承运单")

# 7. 守卫：同一原车不能重复授权第二辆接续车
f2 = post(f"/api/loading/batches/{batch}/followup", {"车牌号": "甘A·00001"})
check("重复接续授权被拦截", not f2["ok"] and "不能重复授权" in f2["message"])

# 8. 守卫：承运单失效后，借重提在原车新增箱被拦截
r4 = post(f"/api/loading/batches/{batch}/resubmit",
          {"lines": [{"采购订单": B, "现场实交箱数": 8}]})
check("失效原车上新增装车被拦截", not r4["ok"] and "承运单已失效" in r4["message"])
check("拦截后 B 账目不动", po(B)["实际已发箱数"] == 0)

# 9. 库管凭接续有效承运单交 B 的 8 箱
l = post(f"/api/loading/batches/{follow}/followup-load",
         {"采购订单": B, "现场实交箱数": 8})
check("接续装车 B 8箱成功", l["ok"], l.get("message", ""))
check("凭当前有效承运单交货", l["active_carrier_order"]["承运单编号"] == flw_view["active"]["承运单编号"])
check("B 履约完成", po(B)["实际已发箱数"] == 8 and po(B)["待交箱数"] == 0
      and po(B)["装车结果"] == "全部已交")

# 10. 守卫：撤回单不能再装车、超量不能交
g1 = post(f"/api/loading/batches/{follow}/followup-load",
          {"采购订单": A, "现场实交箱数": 1})
check("撤回单接续装车被拒", not g1["ok"] and "撤回后续交付" in g1["message"])

# 11. 概览仍为 18 业务模块，运行期集合不外泄
ov = get("/api/overview")
names = [m["name"] for m in ov["modules"]]
check("概览保持18个业务模块", len(names) == 18
      and not ({"loading_batch", "loading_receipt", "carrier_order"} & set(names)))

# 12. 全链路完整性
cc = get("/api/chains/check")
check("三条业务链路完整", cc["_summary"]["all_valid"] and cc["_summary"]["total_errors"] == 0)

print(f"\n通过 {len(passed)} 项，失败 {len(failed)} 项")
if failed:
    print("失败项:", failed)
    raise SystemExit(1)
print("综合验收全部通过")
