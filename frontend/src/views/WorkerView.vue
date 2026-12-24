<script setup lang="ts">
/**
 * Worker 管理：平台级资源，仅拥有 worker:manage 权限点的账号可见（前端隐藏入口，服务端同样校验权限点）。
 *
 * 心跳与离线判定同源：超过 `stale_after_s` 未上报即视为失联。页面可见时按固定间隔刷新，
 * 切到后台则暂停，回到前台立即补一次，避免后台标签页制造无意义查询。
 */
import { computed, onMounted, onUnmounted, ref } from 'vue'

import { describeError } from '@/api/client'
import { listWorkers, type WorkerInstance, type WorkerList } from '@/api/endpoints'
import { formatTime } from '@/utils/runStatus'

/** 轮询间隔不短于 Worker 心跳间隔，避免比上报还频繁的查询压力。 */
const REFRESH_MS = 15_000
/** 「心跳距今」不是实时数据，5 秒一次的本地重算足够，不值得为它增加请求。 */
const TICK_MS = 5_000

const data = ref<WorkerList | null>(null)
const loading = ref(false)
const error = ref<string | null>(null)
const now = ref(Date.now())

const instances = computed(() => data.value?.instances ?? [])
const summary = computed(
  () => data.value?.summary ?? { total: 0, online: 0, running: 0, offline: 0 },
)
const staleAfterS = computed(() => data.value?.stale_after_s ?? 0)
const hasOnline = computed(() => summary.value.online > 0)

let refreshTimer: number | null = null
let tickTimer: number | null = null

function clearRefreshTimer(): void {
  if (refreshTimer !== null) {
    window.clearTimeout(refreshTimer)
    refreshTimer = null
  }
}

function scheduleRefresh(): void {
  clearRefreshTimer()
  // 没有在线实例时数据不会自己变化，继续轮询只是空转
  if (!hasOnline.value || document.hidden) return
  refreshTimer = window.setTimeout(() => {
    refreshTimer = null
    void load({ silent: true })
  }, REFRESH_MS)
}

async function load(options: { silent?: boolean } = {}): Promise<void> {
  if (!options.silent) {
    loading.value = true
    error.value = null
  }
  try {
    data.value = await listWorkers()
    now.value = Date.now()
  } catch (err) {
    if (!options.silent) error.value = describeError(err)
  } finally {
    if (!options.silent) loading.value = false
    scheduleRefresh()
  }
}

function onVisibilityChange(): void {
  if (document.hidden) {
    clearRefreshTimer()
    return
  }
  now.value = Date.now()
  // 回到前台先补一次，不要求用户等下一个周期
  void load({ silent: true })
}

function statusLabel(status: string): string {
  return status === 'ONLINE' ? '在线' : '离线'
}

function heartbeatAgeMs(row: WorkerInstance): number | null {
  const at = new Date(row.last_heartbeat).getTime()
  if (Number.isNaN(at)) return null
  return Math.max(0, now.value - at)
}

/** 在线但心跳已过期：状态还没被离线标记改写，需要额外提示可能失联。 */
function heartbeatStale(row: WorkerInstance): boolean {
  if (!staleAfterS.value) return false
  const age = heartbeatAgeMs(row)
  return age !== null && age > staleAfterS.value * 1000
}

function heartbeatLabel(row: WorkerInstance): string {
  const age = heartbeatAgeMs(row)
  if (age === null) return '未知'
  if (age < 60_000) return `${Math.max(1, Math.round(age / 1000))} 秒前`
  if (age < 3_600_000) return `${Math.round(age / 60_000)} 分钟前`
  if (age < 86_400_000) return `${Math.round(age / 3_600_000)} 小时前`
  return `${Math.round(age / 86_400_000)} 天前`
}

function loadPercent(row: WorkerInstance): number {
  if (!row.max_concurrency) return 0
  return Math.min(100, Math.round((row.running_count / row.max_concurrency) * 100))
}

function saturated(row: WorkerInstance): boolean {
  return row.max_concurrency > 0 && row.running_count >= row.max_concurrency
}

/** 资源采样可能缺失（psutil 不可见），缺失时是「未知」，不是零负载。 */
function hasUsage(value: number | null | undefined): value is number {
  return value !== null && value !== undefined
}

function usageText(value: number | null | undefined): string {
  return hasUsage(value) ? `${value.toFixed(1)}%` : '未知'
}

function cardClass(row: WorkerInstance): Record<string, boolean> {
  return {
    offline: row.status !== 'ONLINE',
    saturated: saturated(row),
  }
}

onMounted(() => {
  document.addEventListener('visibilitychange', onVisibilityChange)
  tickTimer = window.setInterval(() => {
    now.value = Date.now()
  }, TICK_MS)
  void load()
})

onUnmounted(() => {
  document.removeEventListener('visibilitychange', onVisibilityChange)
  clearRefreshTimer()
  if (tickTimer !== null) window.clearInterval(tickTimer)
})
</script>

<template>
  <div>
    <div class="page-head">
      <div>
        <h2 class="page-title">Worker 管理</h2>
        <p class="page-hint">平台级资源，所有用户共享；需 `worker:manage` 权限点可见。</p>
      </div>
      <div class="head-actions">
        <span class="hint">
          {{ hasOnline ? '页面可见时每 15 秒自动刷新' : '没有在线实例，页面不自动刷新' }}
        </span>
        <el-button :loading="loading" @click="load()">刷新</el-button>
      </div>
    </div>

    <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" class="alert">
      <template #default>
        <el-button size="small" @click="load()">重试</el-button>
      </template>
    </el-alert>

    <div class="kpi-row">
      <el-card shadow="never" class="kpi">
        <div class="kpi-label">实例总数</div>
        <div class="kpi-value">{{ summary.total }}</div>
      </el-card>
      <el-card shadow="never" class="kpi">
        <div class="kpi-label">在线</div>
        <div class="kpi-value ok">{{ summary.online }}</div>
      </el-card>
      <el-card shadow="never" class="kpi">
        <div class="kpi-label">执行中任务</div>
        <div class="kpi-value busy">{{ summary.running }}</div>
      </el-card>
      <el-card shadow="never" class="kpi">
        <div class="kpi-label">离线</div>
        <div class="kpi-value muted">{{ summary.offline }}</div>
      </el-card>
    </div>

    <div v-loading="loading" class="card-grid">
      <el-card
        v-for="row in instances"
        :key="row.worker_id"
        shadow="never"
        class="worker-card"
        :class="cardClass(row)"
      >
        <div class="card-head">
          <div class="card-identity">
            <div class="hostname" :title="row.hostname">{{ row.hostname }}</div>
            <div class="worker-id mono" :title="row.worker_id">{{ row.worker_id }}</div>
          </div>
          <div class="tags">
            <el-tag size="small" :type="row.status === 'ONLINE' ? 'success' : 'info'">
              {{ statusLabel(row.status) }}
            </el-tag>
            <el-tag v-if="saturated(row)" size="small" type="danger" effect="dark">已满负荷</el-tag>
          </div>
        </div>

        <div class="metric">
          <div class="metric-head">
            <span class="metric-label">并发</span>
            <span class="metric-value mono">
              {{ row.running_count }} / {{ row.max_concurrency }}
            </span>
          </div>
          <el-progress
            :percentage="loadPercent(row)"
            :stroke-width="6"
            :show-text="false"
            :status="saturated(row) ? 'exception' : undefined"
          />
        </div>

        <div class="metric">
          <div class="metric-head">
            <span class="metric-label">CPU</span>
            <span class="metric-value mono" :class="{ unknown: !hasUsage(row.cpu_usage) }">
              {{ usageText(row.cpu_usage) }}
            </span>
          </div>
          <el-progress
            v-if="hasUsage(row.cpu_usage)"
            :percentage="Math.min(100, Math.max(0, row.cpu_usage))"
            :stroke-width="6"
            :show-text="false"
            :status="row.cpu_usage >= 90 ? 'exception' : undefined"
          />
          <div v-else class="metric-missing">无采样</div>
        </div>

        <div class="metric">
          <div class="metric-head">
            <span class="metric-label">内存</span>
            <span class="metric-value mono" :class="{ unknown: !hasUsage(row.memory_usage) }">
              {{ usageText(row.memory_usage) }}
            </span>
          </div>
          <el-progress
            v-if="hasUsage(row.memory_usage)"
            :percentage="Math.min(100, Math.max(0, row.memory_usage))"
            :stroke-width="6"
            :show-text="false"
            :status="row.memory_usage >= 90 ? 'exception' : undefined"
          />
          <div v-else class="metric-missing">无采样</div>
        </div>

        <div class="card-foot">
          <span class="foot-label">心跳</span>
          <span
            class="foot-value"
            :class="{ warn: heartbeatStale(row) }"
            :title="formatTime(row.last_heartbeat)"
          >
            {{ heartbeatLabel(row) }}
            <template v-if="heartbeatStale(row)">（可能失联）</template>
          </span>
        </div>
      </el-card>
    </div>

    <el-empty
      v-if="!loading && !error && !instances.length"
      description="尚未有 Worker 上报心跳，请先启动执行 Worker 进程。"
    />
  </div>
</template>

<style scoped>
.page-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 16px;
}

.page-head .page-title {
  margin: 0;
}

.page-hint {
  margin: 4px 0 0;
  font-size: 12px;
  color: #6b7280;
}

.head-actions {
  display: flex;
  gap: 12px;
  align-items: center;
}

.hint {
  font-size: 12px;
  color: #6b7280;
}

.alert {
  margin-bottom: 12px;
}

.kpi-row {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 16px;
}

.kpi :deep(.el-card__body) {
  padding: 12px 16px;
}

.kpi-label {
  font-size: 12px;
  color: #6b7280;
}

.kpi-value {
  margin-top: 4px;
  font-size: 22px;
  font-weight: 600;
  line-height: 1.2;
}

.kpi-value.ok {
  color: #22a06b;
}

.kpi-value.busy {
  color: #3b5bdb;
}

.kpi-value.muted {
  color: #98a2b3;
}

.card-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 12px;
}

.worker-card {
  border-radius: 10px;
  border: 1px solid #e5e7eb;
}

/* 离线：整体降饱和，避免与在线实例混淆 */
.worker-card.offline {
  background: #fafafa;
  border-color: #e5e7eb;
  color: #9ca3af;
}

.worker-card.saturated {
  border-color: #f0a8aa;
  box-shadow: 0 0 0 1px #f7d4d5 inset;
}

.worker-card :deep(.el-card__body) {
  padding: 14px 16px;
}

.card-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 12px;
}

.card-identity {
  min-width: 0;
}

.hostname {
  font-size: 15px;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.worker-id {
  margin-top: 2px;
  font-size: 11px;
  color: #9ca3af;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tags {
  display: flex;
  flex: none;
  gap: 4px;
}

.metric {
  margin-bottom: 10px;
}

.metric-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  margin-bottom: 4px;
}

.metric-label {
  font-size: 12px;
  color: #6b7280;
}

.metric-value {
  font-size: 12px;
  font-weight: 600;
}

.metric-value.unknown {
  color: #9ca3af;
  font-weight: 400;
}

.metric-missing {
  font-size: 11px;
  color: #c0c4cc;
}

.card-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-top: 8px;
  border-top: 1px dashed #eef0f3;
}

.foot-label {
  font-size: 12px;
  color: #6b7280;
}

.foot-value {
  font-size: 12px;
  color: #374151;
}

.foot-value.warn {
  color: #d97706;
  font-weight: 600;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
</style>
