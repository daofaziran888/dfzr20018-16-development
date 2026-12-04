import { fetchJson, postJson } from './client'
import { moduleMeta } from '@/data/modules'
import type {
  ActionResult,
  BatchSubmitResult,
  CarrierOrder,
  ChainCheckReport,
  EntryRow,
  FollowupLoadResult,
  LoadingBatch,
  LoadingLineInput,
  LoadingPendingOrder,
  LoadingReceipt,
  OverviewResult,
  PageResult,
  CrossModuleResult,
} from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters)
  query.set('size', '200')
  const items: EntryRow[] = []
  for (let page = 1; ; page++) {
    query.set('page', String(page))
    const result: PageResult = await fetchJson(`/api/${key}?${query}`)
    items.push(...result.items)
    if (!result.items.length || items.length >= result.total) {
      return { ...result, items, total: items.length }
    }
  }
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  return await postJson(`/api/${key}`, { values })
}

export async function runAction(
  key: string,
  id: number,
  action: string,
): Promise<ActionResult> {
  return await postJson(`/api/${key}/${id}/actions`, { action })
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await fetch(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  return await fetchJson('/api/overview')
}

/** 跨模块关联查询：查询 target 模块中引用 source 模块中 sourceId 的记录 */
export async function crossModuleQuery(
  sourceModule: string,
  sourceId: number,
  targetModule: string,
  linkField?: string,
): Promise<CrossModuleResult> {
  const params = new URLSearchParams()
  if (linkField) params.set('link_field', linkField)
  const query = params.toString()
  return await fetchJson(`/api/cross/${sourceModule}/${sourceId}/${targetModule}${query ? '?' + query : ''}`)
}

/** 查看模块的跨模块引用关系 */
export async function moduleReferences(module: string): Promise<{
  module: string
  entity: string
  references_out: Record<string, string>
  referenced_by: { module: string; via_field: string }[]
}> {
  return await fetchJson(`/api/refs/${module}`)
}

/** 全程链路追踪：从任意模块的记录出发，获取完整上下游链路 */
export async function traceEntryChain(
  module: string,
  entryId: number,
): Promise<{
  entry: { module: string; id: number; data: Record<string, unknown> }
  upstream: { module: string; field: string; value: string; data: Record<string, unknown> }[]
  downstream: { module: string; field: string; value: string; data: Record<string, unknown> }[]
  upstream_count: number
  downstream_count: number
}> {
  return await fetchJson(`/api/trace/${module}/${entryId}`)
}

/** 全链路完整性校验：检查所有三条业务链路的跨模块引用是否都有效 */
export async function checkChains(): Promise<ChainCheckReport> {
  return await fetchJson('/api/chains/check')
}

// ---- 同车批量装车 ----------------------------------------------------------

/** 按承运单位查询可多选的待装采购订单 */
export async function loadingPendingOrders(carrier: string): Promise<{
  承运单位: string
  items: LoadingPendingOrder[]
  total: number
}> {
  const query = new URLSearchParams({ 承运单位: carrier })
  return await fetchJson(`/api/loading/pending?${query.toString()}`)
}

/** 一次提交同车多条订单的现场实交箱数 */
export async function submitLoadingBatch(
  carrier: string,
  vehicleNo: string,
  lines: LoadingLineInput[],
): Promise<BatchSubmitResult> {
  return await postJson('/api/loading/batches', { 承运单位: carrier, 车牌号: vehicleNo, lines })
}

/** 重提整车：幂等对账，已实交箱不重复记账 */
export async function resubmitLoadingBatch(
  batchNo: string,
  lines: LoadingLineInput[],
): Promise<BatchSubmitResult> {
  return await postJson(`/api/loading/batches/${batchNo}/resubmit`, { lines })
}

/** 列出全部同车批装单 */
export async function listLoadingBatches(): Promise<{ items: LoadingBatch[]; total: number }> {
  return await fetchJson('/api/loading/batches')
}

/** 同车队下一辆空位车承接 */
export async function createFollowupBatch(
  sourceBatchNo: string,
  vehicleNo: string,
): Promise<{ ok: boolean; message: string; 批装单?: LoadingBatch }> {
  return await postJson(`/api/loading/batches/${sourceBatchNo}/followup`, { 车牌号: vehicleNo })
}

/** 库管凭当前有效承运单办理下一次实际装车 */
export async function followupLoad(
  batchNo: string,
  purchaseNo: string,
  boxes: number,
): Promise<FollowupLoadResult> {
  return await postJson(`/api/loading/batches/${batchNo}/followup-load`, {
    采购订单: purchaseNo,
    现场实交箱数: boxes,
  })
}

/** 核对当前可用哪张承运单 */
export async function activeCarrierOrder(batchNo: string): Promise<{
  批装编号: string
  active: CarrierOrder | null
  all: CarrierOrder[]
}> {
  return await fetchJson(`/api/loading/carrier-orders/${batchNo}`)
}

/** 采购侧凭同车装车回执查核每笔实际已发 */
export async function receiptsOfOrder(purchaseNo: string): Promise<{
  采购订单: string
  订单: EntryRow | null
  receipts: LoadingReceipt[]
  回执合计实交箱数: number
  total: number
}> {
  return await fetchJson(`/api/loading/receipts/${purchaseNo}`)
}