# 中药材种植溯源管理平台

种植户、质检员和采购商协作管理中药材从种源选育、田间管理、采收加工到流通溯源的全链条数据，确保每批药材可追溯至具体地块与农事操作。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/views/LoadingView.vue        同车批量装车工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/routers/loading.py   同车批量装车专用接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/loading.py  批装/回执/承运单状态流转
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据（含跨模块根事务）
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 种源管理 | `seed_source` | 种源档案 | 品种名称、种源产地、供应单位 |
| 地块台账 | `plot` | 种植地块 | 地块编号、面积亩数、土壤类型 |
| 农事记录 | `cultivation` | 农事台账 | 操作类型、操作日期、使用农资 |
| 农药施用 | `pesticide` | 施药记录 | 农药名称、稀释倍数、施用面积 |
| 施肥管理 | `fertilizer` | 施肥记录 | 肥料名称、施用量、施用方式 |
| 灌溉排涝 | `irrigation` | 灌溉记录 | 灌溉方式、用水量、灌溉时段 |
| 生长观测 | `growth` | 观测记录 | 观测日期、株高厘米、叶片数 |
| 采收记录 | `harvest` | 采收批次 | 采收日期、采收部位、鲜重公斤 |
| 产地加工 | `processing` | 加工记录 | 加工方法、加工日期、成品名称 |
| 质量检测 | `quality_test` | 检测报告 | 检测项目、检测标准、检测结果 |
| 仓储管理 | `warehouse` | 入库记录 | 批次编号、入库数量、仓储条件 |
| 溯源码 | `trace_code` | 溯源码 | 溯源码号、关联批次、生成日期 |
| 认证管理 | `certification` | 认证档案 | 认证类型、认证机构、发证日期 |
| 采购订单 | `purchase` | 订单 | 采购商、药材品种、订购数量、订购箱数、实际已发箱数、待交箱数 |
| 出库发运 | `shipment` | 发运单 | 发运批次、承运单位、发运日期 |
| 退货处理 | `return_order` | 退货单 | 退货原因、退货数量、申请日期 |
| 行情监测 | `price_trend` | 行情数据 | 药材品种、市场报价、报价日期 |
| 产量年报 | `annual_output` | 年报统计 | 统计年度、总产量公斤、平均亩产 |

## 同车批量装车

出库发运新增「同车批量装车」工作台（`/loading`），按承运单位多选待装采购订单，
一次提交同车多条订单的现场实交箱数。领域逻辑集中在 `app/services/loading.py`，
数据落在三个运行期集合（不计入 18 个业务模块的概览统计）：

- `loading_batch`：同车批装单，含按采购逐条的装车结果；
- `loading_receipt`：同车装车回执，一笔采购的一次实际装车对应一张，可追溯承运单；
- `carrier_order`：承运单，同一批次链路只允许一张「有效」单。

关键规则：

- 批装与采购以实交箱关联，确认响应「按采购逐条结果」落账，B 单的箱不会算到 A 单；
- 采购订单消费回执，分别累计实际已发箱数与待交箱数，可凭回执查核；
- 重提整车按已确认实交数幂等对账，只对新增箱补开回执，已交箱不重复记账；
- 采购「撤回后续交付」只冻结未实交箱，已实交部分继续算履约；同批其他订单保留办理结果；
- 接续车承接时原车承运单立即失效，原车与接续车不能同时领这批货，且同一原车只能授权一次接续；
- 承运单失效后，原车上的新增装车（含借重提混入）一律拦截，须走接续装车。

接口前缀 `/api/loading`：`GET /pending`、`POST /batches`、
`POST /batches/{号}/resubmit`、`POST /batches/{号}/followup`、
`POST /batches/{号}/followup-load`、`GET /carrier-orders/{号}`、
`GET /receipts/{采购订单号}`。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
- 跨模块的一次写入（如批装同时改批装单、回执、承运单、采购）走 `store.transaction()` 根事务。
- 后端领域规则测试在 `backend/tests/`，用标准库 `unittest`，无需额外依赖。
