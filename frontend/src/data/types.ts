/** 工作台的记录、分页结果与操作回执。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  hold?: { action: string; source: string; match_field: string; source_status: string; message: string } | null
  metrics: string[]
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}

export type CrossModuleResult = {
  source: { module: string; id: number; entry: EntryRow | null }
  target_module: string
  link_field: string
  items: EntryRow[]
  count: number
}

export type ChainCheckSummary = {
  total_chains: number
  total_errors: number
  all_valid: boolean
}

export type ChainCheckReport = {
  [variety: string]: { entries: number; errors: string[]; status: string }
} & {
  _summary: ChainCheckSummary
}

/** 同车批量装车 */
export type LoadingPendingOrder = {
  采购订单: string
  采购商: string
  药材品种: string
  订购箱数: number
  实际已发箱数: number
  待交箱数: number
  承运单位: string
  装车结果: string
}

export type LoadingLineInput = {
  采购订单: string
  现场实交箱数: number
}

export type LoadingLine = LoadingLineInput & {
  订购箱数: number
  本次申报箱数: number
  本次实交箱数: number
  累计实交箱数: number
  待交箱数: number
  装车结果: string
  备注: string
}

export type LoadingBatch = {
  id: number
  批装编号: string
  承运单位: string
  车牌号: string
  装车日期: string
  status: string
  pending: boolean
  abnormal: boolean
  lines: LoadingLine[]
  承运单编号: string
  有效承运单编号: string
  来源批装编号: string | null
  warnings: string[]
  有无实交: boolean
}

export type LoadingReceipt = {
  回执编号: string
  批装编号: string
  采购订单: string
  采购商: string
  承运单位: string
  车牌号: string
  本次实交箱数: number
  装车日期: string
  承运单编号: string | null
  回执状态: string
}

export type CarrierOrder = {
  承运单编号: string
  批装编号: string
  来源批装编号: string | null
  承运单位: string
  车牌号: string
  承运单类型: string
  承运单状态: string
  装车日期: string
  失效原因: string | null
}

export type PerOrderLoadingResult = {
  本次实交箱数: number
  累计实交箱数: number
  待交箱数: number
  装车结果: string
}

export type BatchSubmitResult = {
  ok: boolean
  message: string
  批装单?: LoadingBatch
  本次回执?: LoadingReceipt[]
  按采购逐条结果?: Record<string, PerOrderLoadingResult>
  warnings?: string[]
  幂等重提?: boolean
}

export type FollowupLoadResult = {
  ok: boolean
  message: string
  batch?: LoadingBatch
  receipt?: LoadingReceipt
  active_carrier_order?: CarrierOrder
}
