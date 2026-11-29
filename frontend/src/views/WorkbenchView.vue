<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <!-- 排车失败后不再只有退回提示：直接提供办理无花窗转场待办的入口 -->
    <div v-if="failedRow" class="retry-banner" data-testid="retry-banner">
      <div class="retry-text">
        <strong>计划 {{ failedRow.登记编号 }}（#{{ failedRow.id }}）排车退回：</strong>
        <span>{{ errorMessage }}</span>
      </div>
      <div class="page-actions">
        <button class="btn ghost" type="button" @click="dismissFailure">知道了</button>
        <button
          v-if="meta.key === 'migration'"
          class="btn primary"
          data-testid="open-receipt"
          type="button"
          :disabled="registering"
          @click="registerReceiptFromFailure"
        >
          {{ registering ? '登记中…' : '办理无花窗转场待办' }}
        </button>
      </div>
    </div>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}{{ isOptional(field) ? '（选填）' : '' }}</span>
          <input
            v-model="createValues[field]"
            :data-testid="`create-${field}`"
            :required="!isOptional(field)"
          />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <!-- 可复排回执重试排车：可调整新班次的转运日期与车辆，默认带出原计划值 -->
    <div v-if="rescheduleRow" class="modal-backdrop" data-testid="reschedule-modal">
      <form class="modal" @submit.prevent="submitReschedule">
        <h3>用回执 {{ rescheduleRow.回执编号 }} 重试排车</h3>
        <p class="page-desc">原计划号：{{ rescheduleRow.原计划号 }}；仅当转运日落入目的地已核准花窗时才能发车。</p>
        <label class="create-field">
          <span>转运日期</span>
          <input v-model="rescheduleValues.转运日期" data-testid="reschedule-转运日期" type="date" required />
        </label>
        <label class="create-field">
          <span>运输车辆</span>
          <input v-model="rescheduleValues.运输车辆" data-testid="reschedule-运输车辆" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="rescheduleRow = null">取消</button>
          <button class="btn primary" data-testid="submit-reschedule" type="submit" :disabled="rescheduling">
            {{ rescheduling ? '排车中…' : '重试排车' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
      <span v-if="successMessage" class="success-text">{{ successMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  moduleMeta,
  registerReceipt,
  runAction as applyAction,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const successMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const failedRow = ref<EntryRow | null>(null)
const registering = ref(false)
const rescheduleRow = ref<EntryRow | null>(null)
const rescheduling = ref(false)
const rescheduleValues = ref<Record<string, string>>({ 转运日期: '', 运输车辆: '' })

const optionalSet = new Set(meta.optionalFields ?? [])
function isOptional(field: string): boolean {
  return optionalSet.has(field)
}

const pendingCount = computed(() => rows.value.filter((row) => row.pending).length)
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: pendingCount.value },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === meta.statuses[meta.statuses.length - 1]).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  successMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    successMessage.value = result.message
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

function dismissFailure() {
  failedRow.value = null
  errorMessage.value = ''
}

// 排车失败工作台入口：凭原计划登记复查，生成可复排回执并落到无花窗转场待办。
async function registerReceiptFromFailure() {
  if (!failedRow.value) return
  registering.value = true
  errorMessage.value = ''
  try {
    const result = await registerReceipt(Number(failedRow.value.id))
    if (!result.ok) throw new Error(result.message)
    successMessage.value = `${result.message}，可在「无花窗转场待办」中核对原计划号并重试排车`
    failedRow.value = null
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '回执登记失败'
  } finally {
    registering.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  successMessage.value = ''

  // 回执的重试排车先打开班次弹窗，确认新班次参数后再提交
  if (meta.key === 'migration_receipt' && action === '重试排车') {
    rescheduleRow.value = row
    rescheduleValues.value = {
      转运日期: String(row.转运日期 ?? ''),
      运输车辆: String(row.运输车辆 ?? ''),
    }
    return
  }

  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) {
      // 失败不再只给一句退回：转场排车失败时挂出办理无花窗转场待办的入口
      failedRow.value = row
      throw new Error(result.message)
    }
    successMessage.value = result.message
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

async function submitReschedule() {
  if (!rescheduleRow.value) return
  rescheduling.value = true
  errorMessage.value = ''
  try {
    const result = await applyAction(
      meta.key,
      Number(rescheduleRow.value.id),
      '重试排车',
      { 转运日期: rescheduleValues.value.转运日期, 运输车辆: rescheduleValues.value.运输车辆 },
    )
    if (!result.ok) throw new Error(result.message)
    rescheduleRow.value = null
    successMessage.value = result.message
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '复排失败'
  } finally {
    rescheduling.value = false
  }
}

async function reload() {
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>
