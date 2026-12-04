// 通过 Vite 代理模拟 LoadingView 的完整操作序列。
const BASE = 'http://127.0.0.1:5173'

const get = async (p, q) => {
  const url = BASE + p + (q ? '?' + new URLSearchParams(q) : '')
  const r = await fetch(url)
  if (!r.ok) throw new Error(`GET ${p} -> ${r.status}`)
  return r.json()
}
const post = async (p, b) => {
  const r = await fetch(BASE + p, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(b),
  })
  if (!r.ok) throw new Error(`POST ${p} -> ${r.status}`)
  return r.json()
}

const pending = await get('/api/loading/pending', { 承运单位: '顺丰医药冷链物流' })
console.log('待装多选:', pending.items.map((i) => `${i.采购订单}(${i.待交箱数}箱)`).join(', '))

const submit = await post('/api/loading/batches', {
  承运单位: '顺丰医药冷链物流',
  车牌号: '甘A·12345',
  lines: [
    { 采购订单: 'PURC-010', 现场实交箱数: 4 },
    { 采购订单: 'PURC-011', 现场实交箱数: 0 },
  ],
})
console.log('批量装车:', submit.ok, submit.批装单.批装编号)
const batchNo = submit.批装单.批装编号

const withdraw = await post('/api/purchase/10/actions', { action: '撤回后续交付' })
console.log('撤回A:', withdraw.ok, '-', withdraw.message)

const resubmit = await post(`/api/loading/batches/${batchNo}/resubmit`, {
  lines: [
    { 采购订单: 'PURC-010', 现场实交箱数: 12 },
    { 采购订单: 'PURC-011', 现场实交箱数: 0 },
  ],
})
console.log(
  '重提逐行:',
  resubmit.批装单.lines.map((l) => `${l.采购订单}=${l.装车结果}(待交${l.待交箱数})`).join(', '),
)

const followup = await post(`/api/loading/batches/${batchNo}/followup`, { 车牌号: '甘A·67890' })
console.log('接续车:', followup.ok, followup.批装单.批装编号)
const followNo = followup.批装单.批装编号

const carrier = await get(`/api/loading/carrier-orders/${followNo}`)
console.log('有效承运单:', carrier.active.承运单编号, carrier.active.承运单类型)

const loaded = await post(`/api/loading/batches/${followNo}/followup-load`, {
  采购订单: 'PURC-011',
  现场实交箱数: 8,
})
console.log('接续装车 B 8箱:', loaded.ok, '回执', loaded.receipt.回执编号)

const batches = await get('/api/loading/batches')
const followBatch = batches.items.find((b) => b.批装编号 === followNo)
console.log('批装单列表:', batches.total, '张; 接续单状态:', followBatch.status)

const rc = await get('/api/loading/receipts/PURC-011')
console.log('B 回执查核:', rc.total, '张 合计', rc.回执合计实交箱数, '箱')

const po = await get('/api/purchase/11')
console.log('B 采购台账: 已发', po.实际已发箱数, '待交', po.待交箱数, po.装车结果)

const allOk =
  submit.ok &&
  withdraw.ok &&
  resubmit.ok &&
  followup.ok &&
  loaded.ok &&
  carrier.active.承运单状态 === '有效' &&
  po.实际已发箱数 === 8 &&
  po.待交箱数 === 0
console.log(allOk ? '\n前端代理全链路验证通过' : '\n验证失败')
process.exitCode = allOk ? 0 : 1
