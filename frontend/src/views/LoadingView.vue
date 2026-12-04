<template>
  <section class="page" data-module="loading">
    <header class="page-head">
      <div>
        <h2>同车批量装车</h2>
        <p class="page-desc">
          出库发运按承运单位多选待装采购订单，一次提交同车多条订单的现场实交箱数；
          采购订单凭同车装车回执逐条确认履约，原车与接续车只允许一张有效承运单。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" type="button" data-testid="refresh-batches" @click="loadBatches">刷新批装单</button>
      </div>
    </header>

    <p v-if="infoMessage" class="info-text">{{ infoMessage }}</p>
    <p v-if="errorMessage" class="error-text">{{ errorMessage }}</p>

    <!-- 第一步：按承运单位多选待装订单 -->
    <article class="panel">
      <h3>第一步 · 按承运单位多选待装订单</h3>
      <form class="filter-bar" @submit.prevent="loadPending">
        <label class="filter-item">
          <span>承运单位</span>
          <input v-model="carrier" data-testid="carrier-input" placeholder="如：顺丰医药冷链物流" required />
        </label>
        <label class="filter-item">
          <span>本车车牌号</span>
          <input v-model="plateNo" data-testid="plate-input" placeholder="如：甘A·12345" required />
        </label>
        <button class="btn primary" data-testid="query-pending" type="submit">查询待装订单</button>
      </form>

      <div class="table-scroll">
        <table class="data-table">
          <thead>
            <tr>
              <th>选择</th>
              <th>采购订单</th>
              <th>采购商</th>
              <th>药材品种</th>
              <th>订购箱数</th>
              <th>已实交</th>
              <th>待交箱数</th>
              <th>承运安排</th>
              <th>装车结果</th>
              <th>现场实交箱数</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="order in pendingOrders" :key="order.采购订单">
              <td>
                <input v-model="checkedOrders" type="checkbox" :value="order.采购订单"
                       :data-testid="`check-${order.采购订单}`" />
              </td>
              <td>{{ order.采购订单 }}</td>
              <td>{{ order.采购商 }}</td>
              <td>{{ order.药材品种 }}</td>
              <td>{{ order.订购箱数 }}</td>
              <td>{{ order.实际已发箱数 }}</td>
              <td>{{ order.待交箱数 }}</td>
              <td>{{ order.承运单位 }}</td>
              <td>{{ order.装车结果 }}</td>
              <td>
                <input
                  v-model.number="boxInputs[order.采购订单]"
                  class="box-input"
                  type="number"
                  min="0"
                  :max="order.待交箱数"
                  :data-testid="`boxes-${order.采购订单}`"
                />
              </td>
            </tr>
            <tr v-if="!pendingOrders.length">
              <td colspan="10" class="empty-state">输入承运单位后查询可同车批装的待装订单</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div class="page-actions panel-actions">
        <button class="btn primary" data-testid="submit-batch" type="button"
                :disabled="submitting || !checkedOrders.length" @click="submitBatch">
          {{ submitting ? '提交中…' : '批量装车（一次提交同车实交箱数）' }}
        </button>
      </div>
    </article>

    <!-- 第二步：批装单与办理动作 -->
    <article class="panel">
      <h3>第二步 · 批装单、承运单与接续办理</h3>
      <div v-for="batch in batches" :key="batch.批装编号" class="batch-card"
           :data-testid="`batch-${batch.批装编号}`">
        <div class="batch-head">
          <div>
            <strong>{{ batch.批装编号 }}</strong>
            <span class="badge" :class="batch.status === '已确认' ? 'badge-ok' : 'badge-pending'">
              {{ batch.status }}
            </span>
            <span v-if="batch.来源批装编号" class="badge badge-follow">接续自 {{ batch.来源批装编号 }}</span>
          </div>
          <div class="batch-meta">
            <span>{{ batch.承运单位 }}</span>
            <span>车牌 {{ batch.车牌号 }}</span>
            <span>{{ batch.装车日期 }}</span>
            <span>有效承运单：{{ batch.有效承运单编号 }}</span>
          </div>
          <div class="row-actions">
            <button class="link" type="button" :data-testid="`resubmit-${batch.批装编号}`"
                    @click="openResubmit(batch)">重提整车</button>
            <button class="link" type="button" :data-testid="`carrier-${batch.批装编号}`"
                    @click="checkCarrier(batch)">核对承运单</button>
            <button v-if="!batch.来源批装编号" class="link" type="button"
                    :data-testid="`followup-${batch.批装编号}`" @click="openFollowup(batch)">
              接续车承接
            </button>
            <button class="link" type="button" :data-testid="`load-${batch.批装编号}`"
                    @click="openFollowupLoad(batch)">接续装车</button>
          </div>
        </div>

        <table class="data-table sub-table">
          <thead>
            <tr>
              <th>采购订单</th>
              <th>订购箱数</th>
              <th>本次申报</th>
              <th>本次实交</th>
              <th>累计实交</th>
              <th>待交箱数</th>
              <th>装车结果</th>
              <th>备注</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="line in batch.lines" :key="line.采购订单">
              <td>{{ line.采购订单 }}</td>
              <td>{{ line.订购箱数 }}</td>
              <td>{{ line.本次申报箱数 }}</td>
              <td>{{ line.本次实交箱数 }}</td>
              <td>{{ line.累计实交箱数 }}</td>
              <td>{{ line.待交箱数 }}</td>
              <td>
                <span class="badge" :class="lineBadgeClass(line.装车结果)">{{ line.装车结果 }}</span>
              </td>
              <td>{{ line.备注 || '—' }}</td>
            </tr>
          </tbody>
        </table>
        <ul v-if="batch.warnings && batch.warnings.length" class="warning-list">
          <li v-for="(warning, index) in batch.warnings" :key="index">{{ warning }}</li>
        </ul>
      </div>
      <p v-if="!batches.length" class="empty-state">暂无批装单，完成第一步批量装车后在此跟踪办理结果。</p>
    </article>

    <!-- 第三步：凭同车回执查核 -->
    <article class="panel">
      <h3>第三步 · 凭同车装车回执查核采购履约</h3>
      <form class="filter-bar" @submit.prevent="queryReceipts">
        <label class="filter-item">
          <span>采购订单编号</span>
          <input v-model="receiptQuery" data-testid="receipt-query" placeholder="如：PURC-010" required />
        </label>
        <button class="btn primary" data-testid="receipt-search" type="submit">查核回执</button>
      </form>
      <div v-if="receiptView" class="table-scroll">
        <p class="page-desc">
          回执 {{ receiptView.total }} 张，合计实交 {{ receiptView.回执合计实交箱数 }} 箱；
          订单台账：已发 {{ receiptView.订单?.实际已发箱数 ?? '—' }} 箱，
          待交 {{ receiptView.订单?.待交箱数 ?? '—' }} 箱，
          装车结果「{{ receiptView.订单?.装车结果 ?? '—' }}」
        </p>
        <table class="data-table">
          <thead>
            <tr>
              <th>回执编号</th>
              <th>批装单</th>
              <th>承运单位</th>
              <th>车牌号</th>
              <th>本次实交箱数</th>
              <th>承运单编号</th>
              <th>装车日期</th>
              <th>状态</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="receipt in receiptView.receipts" :key="receipt.回执编号">
              <td>{{ receipt.回执编号 }}</td>
              <td>{{ receipt.批装编号 }}</td>
              <td>{{ receipt.承运单位 }}</td>
              <td>{{ receipt.车牌号 }}</td>
              <td>{{ receipt.本次实交箱数 }}</td>
              <td>{{ receipt.承运单编号 ?? '—' }}</td>
              <td>{{ receipt.装车日期 }}</td>
              <td>{{ receipt.回执状态 }}</td>
            </tr>
            <tr v-if="!receiptView.receipts.length">
              <td colspan="8" class="empty-state">该采购订单暂无装车回执</td>
            </tr>
          </tbody>
        </table>
      </div>
    </article>

    <!-- 重提整车弹窗 -->
    <div v-if="resubmitTarget" class="modal-backdrop" data-testid="resubmit-modal">
      <form class="modal" @submit.prevent="confirmResubmit">
        <h3>重提整车 · {{ resubmitTarget.批装编号 }}</h3>
        <p class="page-desc">按已确认实交数幂等对账：只对新增箱数补开回执，已实交箱不会重复记账。</p>
        <label v-for="line in resubmitTarget.lines" :key="line.采购订单" class="create-field">
          <span>{{ line.采购订单 }}（已实交 {{ line.累计实交箱数 }} / 订购 {{ line.订购箱数 }}）</span>
          <input v-model.number="resubmitInputs[line.采购订单]" type="number" min="0"
                 :max="line.订购箱数" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="resubmitTarget = null">取消</button>
          <button class="btn primary" type="submit">确认重提</button>
        </div>
      </form>
    </div>

    <!-- 接续车弹窗 -->
    <div v-if="followupTarget" class="modal-backdrop" data-testid="followup-modal">
      <form class="modal" @submit.prevent="confirmFollowup">
        <h3>接续车承接 · {{ followupTarget.批装编号 }}</h3>
        <p class="page-desc">同车队下一辆空位车承接；生成接续承运单后原车承运单立即失效，两车不能同时领这批货。</p>
        <label class="create-field">
          <span>接续车牌号（不能与原车 {{ followupTarget.车牌号 }} 相同）</span>
          <input v-model="followupPlate" data-testid="followup-plate" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="followupTarget = null">取消</button>
          <button class="btn primary" type="submit">生成接续批装</button>
        </div>
      </form>
    </div>

    <!-- 接续装车弹窗 -->
    <div v-if="loadTarget" class="modal-backdrop" data-testid="followup-load-modal">
      <form class="modal" @submit.prevent="confirmFollowupLoad">
        <h3>接续装车 · {{ loadTarget.批装编号 }}</h3>
        <p class="page-desc">库管凭当前有效承运单 {{ loadTarget.有效承运单编号 }} 交货。</p>
        <label class="create-field">
          <span>采购订单</span>
          <select v-model="loadPurchase" data-testid="load-purchase">
            <option v-for="line in loadTarget.lines" :key="line.采购订单" :value="line.采购订单">
              {{ line.采购订单 }}（待交 {{ line.待交箱数 }} 箱）
            </option>
          </select>
        </label>
        <label class="create-field">
          <span>本次实交箱数</span>
          <input v-model.number="loadBoxes" data-testid="load-boxes" type="number" min="1" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="loadTarget = null">取消</button>
          <button class="btn primary" type="submit">确认装车并开回执</button>
        </div>
      </form>
    </div>

    <!-- 承运单核对此窗 -->
    <div v-if="carrierView" class="modal-backdrop" data-testid="carrier-modal">
      <div class="modal">
        <h3>承运单核对 · {{ carrierView.批装编号 }}</h3>
        <p class="page-desc">
          当前有效承运单：
          <strong>{{ carrierView.active ? carrierView.active.承运单编号 : '无（原车单已失效）' }}</strong>
        </p>
        <table class="data-table">
          <thead>
            <tr>
              <th>承运单编号</th><th>类型</th><th>车牌号</th><th>状态</th><th>失效原因</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="order in carrierView.all" :key="order.承运单编号">
              <td>{{ order.承运单编号 }}</td>
              <td>{{ order.承运单类型 }}</td>
              <td>{{ order.车牌号 }}</td>
              <td>
                <span class="badge" :class="order.承运单状态 === '有效' ? 'badge-ok' : 'badge-void'">
                  {{ order.承运单状态 }}
                </span>
              </td>
              <td>{{ order.失效原因 ?? '—' }}</td>
            </tr>
          </tbody>
        </table>
        <div class="page-actions">
          <button class="btn primary" type="button" @click="carrierView = null">关闭</button>
        </div>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import {
  activeCarrierOrder,
  createFollowupBatch,
  followupLoad,
  listLoadingBatches,
  loadingPendingOrders,
  receiptsOfOrder,
  resubmitLoadingBatch,
  submitLoadingBatch,
} from '@/api/backend-service'
import type {
  BatchSubmitResult,
  CarrierOrder,
  LoadingBatch,
  LoadingPendingOrder,
  LoadingReceipt,
} from '@/data/types'

const carrier = ref('顺丰医药冷链物流')
const plateNo = ref('')
const pendingOrders = ref<LoadingPendingOrder[]>([])
const checkedOrders = ref<string[]>([])
const boxInputs = ref<Record<string, number>>({})
const submitting = ref(false)

const batches = ref<LoadingBatch[]>([])
const errorMessage = ref('')
const infoMessage = ref('')

const receiptQuery = ref('PURC-010')
const receiptView = ref<{
  采购订单: string
  订单: Record<string, unknown> | null
  receipts: LoadingReceipt[]
  回执合计实交箱数: number
  total: number
} | null>(null)

const resubmitTarget = ref<LoadingBatch | null>(null)
const resubmitInputs = ref<Record<string, number>>({})
const followupTarget = ref<LoadingBatch | null>(null)
const followupPlate = ref('')
const loadTarget = ref<LoadingBatch | null>(null)
const loadPurchase = ref('')
const loadBoxes = ref(0)
const carrierView = ref<{ 批装编号: string; active: CarrierOrder | null; all: CarrierOrder[] } | null>(null)

function fail(message: string) {
  errorMessage.value = message
  infoMessage.value = ''
}

function succeed(message: string) {
  infoMessage.value = message
  errorMessage.value = ''
}

async function loadPending() {
  errorMessage.value = ''
  try {
    const result = await loadingPendingOrders(carrier.value.trim())
    pendingOrders.value = result.items
    checkedOrders.value = result.items.map((item) => item.采购订单)
    boxInputs.value = Object.fromEntries(result.items.map((item) => [item.采购订单, 0]))
  } catch (error) {
    fail(error instanceof Error ? error.message : '待装订单查询失败')
  }
}

async function submitBatch() {
  if (!plateNo.value.trim()) {
    fail('请先填写本车车牌号')
    return
  }
  const lines = checkedOrders.value.map((purchaseNo) => ({
    采购订单: purchaseNo,
    现场实交箱数: Number(boxInputs.value[purchaseNo] ?? 0),
  }))
  if (!lines.length) {
    fail('请至少勾选一条待装采购订单')
    return
  }
  submitting.value = true
  try {
    const result: BatchSubmitResult = await submitLoadingBatch(
      carrier.value.trim(),
      plateNo.value.trim(),
      lines,
    )
    if (!result.ok) {
      fail(result.message)
      return
    }
    const warningText = result.warnings && result.warnings.length
      ? `；提示：${result.warnings.join('；')}`
      : ''
    succeed(`${result.message}（${result.批装单?.批装编号}）${warningText}`)
    await Promise.all([loadBatches(), loadPending()])
  } catch (error) {
    fail(error instanceof Error ? error.message : '批量装车失败')
  } finally {
    submitting.value = false
  }
}

async function loadBatches() {
  try {
    const result = await listLoadingBatches()
    batches.value = result.items
  } catch (error) {
    fail(error instanceof Error ? error.message : '批装单读取失败')
  }
}

function openResubmit(batch: LoadingBatch) {
  resubmitTarget.value = batch
  resubmitInputs.value = Object.fromEntries(
    batch.lines.map((line) => [line.采购订单, line.累计实交箱数]),
  )
}

async function confirmResubmit() {
  if (!resubmitTarget.value) return
  const target = resubmitTarget.value
  const lines = target.lines.map((line) => ({
    采购订单: line.采购订单,
    现场实交箱数: Number(resubmitInputs.value[line.采购订单] ?? line.累计实交箱数),
  }))
  try {
    const result = await resubmitLoadingBatch(target.批装编号, lines)
    if (!result.ok) {
      fail(result.message)
      return
    }
    succeed(`重提对账完成：${result.message}`)
    resubmitTarget.value = null
    await Promise.all([loadBatches(), loadPending()])
  } catch (error) {
    fail(error instanceof Error ? error.message : '重提失败')
  }
}

function openFollowup(batch: LoadingBatch) {
  followupTarget.value = batch
  followupPlate.value = ''
}

async function confirmFollowup() {
  if (!followupTarget.value) return
  try {
    const result = await createFollowupBatch(followupTarget.value.批装编号, followupPlate.value.trim())
    if (!result.ok) {
      fail(result.message)
      return
    }
    succeed(result.message)
    followupTarget.value = null
    await loadBatches()
  } catch (error) {
    fail(error instanceof Error ? error.message : '接续车办理失败')
  }
}

function openFollowupLoad(batch: LoadingBatch) {
  loadTarget.value = batch
  const firstOpen = batch.lines.find((line) => line.待交箱数 > 0 && line.装车结果 !== '撤回冻结')
  loadPurchase.value = firstOpen?.采购订单 ?? batch.lines[0]?.采购订单 ?? ''
  loadBoxes.value = firstOpen?.待交箱数 ?? 0
}

async function confirmFollowupLoad() {
  if (!loadTarget.value) return
  try {
    const result = await followupLoad(
      loadTarget.value.批装编号,
      loadPurchase.value,
      Number(loadBoxes.value),
    )
    if (!result.ok) {
      fail(result.message)
      return
    }
    succeed(result.message)
    loadTarget.value = null
    await Promise.all([loadBatches(), loadPending()])
  } catch (error) {
    fail(error instanceof Error ? error.message : '接续装车失败')
  }
}

async function checkCarrier(batch: LoadingBatch) {
  try {
    carrierView.value = await activeCarrierOrder(batch.批装编号)
  } catch (error) {
    fail(error instanceof Error ? error.message : '承运单核对失败')
  }
}

async function queryReceipts() {
  try {
    receiptView.value = await receiptsOfOrder(receiptQuery.value.trim())
  } catch (error) {
    fail(error instanceof Error ? error.message : '回执查核失败')
  }
}

function lineBadgeClass(status: string): string {
  if (status === '全部已交') return 'badge-ok'
  if (status === '撤回冻结') return 'badge-void'
  if (status === '部分已交') return 'badge-partial'
  return 'badge-pending'
}

onMounted(() => {
  void loadBatches()
  void loadPending()
})
</script>
