<script setup lang="ts">
/**
 * 监控中心：从运行、模型调用与节点三个层次观测执行情况。
 *
 * 概览与异常分布来自 `/metrics/overview`（实时聚合）；
 * 耗时分布来自 `/metrics/runs/trend`（小时预聚合桶，缺失时提示而不是画 0）。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { describeError } from '@/api/client'
import {
  getRunOverview,
  getRunTrace,
  getRunTrend,
  listRuns,
  type RunOverview,
  type RunStatus,
  type RunSummaryItem,
  type TraceNode,
} from '@/api/endpoints'
import BarList from '@/components/charts/BarList.vue'
import LineChart from '@/components/charts/LineChart.vue'
import { formatCount, formatLatency, formatRate, formatTokens } from '@/utils/metricsFormat'
import { formatTime, runStatusLabel, runStatusTagType } from '@/utils/runStatus'
import { aggregateToLocalDays, recentHoursWindow } from '@/utils/trendBuckets'

type WindowKey = '24h' | '7d'

const router = useRouter()

const windowKey = ref<WindowKey>('24h')
const overview = ref<RunOverview | null>(null)
const trendPoints = ref<Array<{ bucket_start: string; p50_latency_ms: number | null; p95_latency_ms: number | null }>>([])
const trendEmpty = ref(false)
const timelineRun = ref<RunSummaryItem | null>(null)
const timelineNodes = ref<TraceNode[]>([])
const timelineEmpty = ref(false)
const loading = ref(false)
const error = ref<string | null>(null)

const terminalStatuses = new Set<string>(['SUCCESS', 'FAILED', 'CANCELLED'])

const windowHours = computed(() => (windowKey.value === '24h' ? 24 : 24 * 7))

/** 7 天视图的本地日骨架：只用它来定位每一天，分位值单独按天取最大值。 */
const dayBuckets = computed(() =>
  aggregateToLocalDays(
    trendPoints.value.map((point) => ({
      bucket_start: point.bucket_start,
      total: 0,
      succeeded: 0,
      failed: 0,
      input_tokens: 0,
      output_tokens: 0,
    })),
    { days: 7 },
  ),
)

const trendLabels = computed(() =>
  windowKey.value === '24h'
    ? trendPoints.value.map((point) => {
        const at = new Date(point.bucket_start)
        return `${String(at.getHours()).padStart(2, '0')}:00`
      })
    : dayBuckets.value.map((day) => day.label),
)

const trendSeries = computed(() => {
  if (windowKey.value === '24h') {
    return [
      {
        name: 'P50',
        color: '#5d8af4',
        area: true,
        values: trendPoints.value.map((point) => point.p50_latency_ms),
      },
      {
        name: 'P95',
        color: '#f59e0b',
        values: trendPoints.value.map((point) => point.p95_latency_ms),
      },
    ]
  }
  // 7 天视图按天取当日内最大的分位值，避免 168 个点压成锯齿
  const days = dayBuckets.value
  const p50: Array<number | null> = days.map(() => null)
  const p95: Array<number | null> = days.map(() => null)
  for (const point of trendPoints.value) {
    const at = new Date(point.bucket_start)
    const key = `${at.getFullYear()}-${String(at.getMonth() + 1).padStart(2, '0')}-${String(at.getDate()).padStart(2, '0')}`
    const index = days.findIndex((day) => day.key === key)
    if (index < 0) continue
    if (point.p50_latency_ms !== null) p50[index] = Math.max(p50[index] ?? 0, point.p50_latency_ms)
    if (point.p95_latency_ms !== null) p95[index] = Math.max(p95[index] ?? 0, point.p95_latency_ms)
  }
  return [
    { name: 'P50', color: '#5d8af4', area: true, values: p50 },
    { name: 'P95', color: '#f59e0b', values: p95 },
  ]
})

const errorBars = computed(() =>
  (overview.value?.errors ?? []).map((item) => ({ label: item.code, value: item.count })),
)

const maxNodeLatency = computed(() =>
  Math.max(1, ...timelineNodes.value.map((node) => node.latency_ms ?? 0)),
)

function nodeWidth(node: TraceNode): string {
  const latency = node.latency_ms ?? 0
  return `${Math.max((latency / maxNodeLatency.value) * 100, 3)}%`
}

function switchWindow(key: WindowKey): void {
  if (windowKey.value === key) return
  windowKey.value = key
  void load()
}

function onWindowChange(value: string | number | boolean | undefined): void {
  if (value === '24h' || value === '7d') switchWindow(value)
}

async function loadTimeline(): Promise<void> {
  timelineEmpty.value = false
  timelineNodes.value = []
  timelineRun.value = null
  try {
    const page = await listRuns({ page_size: 10 })
    const candidate = page.items.find((item) => terminalStatuses.has(item.status))
    if (!candidate) {
      timelineEmpty.value = true
      return
    }
    timelineRun.value = candidate
    const trace = await getRunTrace(candidate.run_id)
    timelineNodes.value = trace.nodes ?? []
    timelineEmpty.value = timelineNodes.value.length === 0
  } catch {
    timelineEmpty.value = true
  }
}

async function load(): Promise<void> {
  loading.value = true
  error.value = null
  try {
    const window = recentHoursWindow(windowHours.value)
    const [overviewData, trendData] = await Promise.all([
      getRunOverview({ start: window.start, end: window.end }),
      getRunTrend({ start: window.start, end: window.end }),
    ])
    overview.value = overviewData
    trendPoints.value = trendData.points.map((point) => ({
      bucket_start: point.bucket_start,
      p50_latency_ms: point.p50_latency_ms ?? null,
      p95_latency_ms: point.p95_latency_ms ?? null,
    }))
    trendEmpty.value =
      !trendData.has_data ||
      trendData.points.every(
        (point) => point.p50_latency_ms === null && point.p95_latency_ms === null,
      )
  } catch (err) {
    error.value = describeError(err)
  } finally {
    loading.value = false
  }
}

async function reload(): Promise<void> {
  await load()
  await loadTimeline()
}

onMounted(() => {
  void reload()
})
</script>

<template>
  <section class="monitoring">
    <header class="page-head">
      <div>
        <h1>监控中心</h1>
        <p class="subtitle">耗时、异常与单次运行的节点追踪</p>
      </div>
      <div class="head-actions">
        <el-radio-group :model-value="windowKey" size="small" @update:model-value="onWindowChange">
          <el-radio-button value="24h">最近 24 小时</el-radio-button>
          <el-radio-button value="7d">最近 7 天</el-radio-button>
        </el-radio-group>
        <el-button :loading="loading" @click="reload">刷新</el-button>
      </div>
    </header>

    <el-alert v-if="error" type="error" :closable="false" :title="error" />

    <div class="kpi-row">
      <article class="card kpi">
        <span class="kpi-label">平均耗时</span>
        <strong class="kpi-value">{{ formatLatency(overview?.avg_latency_ms) }}</strong>
        <span class="kpi-hint">
          P50 {{ formatLatency(overview?.p50_latency_ms) }} · P95 {{ formatLatency(overview?.p95_latency_ms) }}
        </span>
      </article>
      <article class="card kpi">
        <span class="kpi-label">失败运行</span>
        <strong class="kpi-value">{{ formatCount(overview?.failed) }}</strong>
        <span class="kpi-hint">失败率 {{ formatRate(overview?.failure_rate) }} · 终态 {{ formatCount(overview?.completed) }}</span>
      </article>
      <article class="card kpi">
        <span class="kpi-label">模型调用</span>
        <strong class="kpi-value">{{ formatCount(overview?.model_calls) }}</strong>
        <span class="kpi-hint">成功率 {{ formatRate(overview?.success_rate) }}</span>
      </article>
      <article class="card kpi">
        <span class="kpi-label">Token 消耗</span>
        <strong class="kpi-value">
          {{ formatTokens((overview?.input_tokens ?? 0) + (overview?.output_tokens ?? 0)) }}
        </strong>
        <span class="kpi-hint">
          输入 {{ formatTokens(overview?.input_tokens) }} · 输出 {{ formatTokens(overview?.output_tokens) }}
        </span>
      </article>
    </div>

    <div class="grid-two">
      <article class="card">
        <header class="card-head">
          <div>
            <h2>耗时分布</h2>
            <p class="card-hint">按{{ windowKey === '24h' ? '小时' : '天' }}的 P50 / P95 耗时</p>
          </div>
        </header>
        <LineChart :series="trendSeries" :labels="trendLabels" :height="210">
          <template #empty>
            {{ trendEmpty ? '暂无趋势数据，需要指标聚合任务运行' : '该窗口内没有已结束的运行' }}
          </template>
        </LineChart>
      </article>

      <article class="card">
        <header class="card-head">
          <div>
            <h2>异常类型分布</h2>
            <p class="card-hint">失败运行与失败工具调用的错误分类</p>
          </div>
        </header>
        <BarList :items="errorBars" default-color="#e5484d">
          <template #empty>窗口内无异常</template>
        </BarList>
      </article>
    </div>

    <article class="card">
      <header class="card-head">
        <div>
          <h2>节点执行追踪</h2>
          <p class="card-hint">
            {{ timelineRun ? `最近一次结束的运行 · ${formatTime(timelineRun.started_at)}` : '最近一次结束的运行' }}
          </p>
        </div>
        <el-button
          v-if="timelineRun"
          text
          type="primary"
          @click="router.push(`/runs/${timelineRun.run_id}`)"
        >
          打开运行详情
        </el-button>
      </header>

      <el-empty v-if="timelineEmpty" description="窗口内暂无可展示的节点数据" />
      <div v-else class="timeline">
        <div
          v-for="node in timelineNodes"
          :key="node.span_id"
          class="node"
          :class="{ failed: node.status === 'FAILED' }"
        >
          <span class="node-seq">{{ node.seq }}</span>
          <span class="node-name mono">{{ node.node_name }}</span>
          <span class="node-track">
            <span class="node-fill" :style="{ width: nodeWidth(node) }" />
          </span>
          <span class="node-latency">{{ formatLatency(node.latency_ms) }}</span>
          <el-tag size="small" :type="runStatusTagType(node.status)">
            {{ runStatusLabel(node.status) }}
          </el-tag>
        </div>
      </div>
    </article>
  </section>
</template>

<style scoped>
.monitoring {
  display: grid;
  gap: 16px;
}

.page-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.page-head h1 {
  margin: 0;
  font-size: 20px;
  color: #101828;
}

.subtitle {
  margin: 4px 0 0;
  font-size: 12px;
  color: #98a2b3;
}

.head-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

.card {
  background: #fff;
  border: 1px solid #eef1f6;
  border-radius: 14px;
  padding: 16px 18px;
}

.kpi-row {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
}

.kpi {
  display: grid;
  gap: 6px;
}

.kpi-label {
  font-size: 12px;
  color: #98a2b3;
}

.kpi-value {
  font-size: 24px;
  line-height: 1.1;
  color: #101828;
}

.kpi-hint {
  font-size: 11px;
  color: #98a2b3;
}

.grid-two {
  display: grid;
  grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr);
  gap: 14px;
}

.card-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  margin-bottom: 12px;
}

.card-head h2 {
  margin: 0;
  font-size: 14px;
  color: #182230;
}

.card-hint {
  margin: 3px 0 0;
  font-size: 11px;
  color: #98a2b3;
}

.timeline {
  display: grid;
  gap: 10px;
}

.node {
  display: grid;
  grid-template-columns: 40px 140px minmax(0, 1fr) 70px 90px;
  align-items: center;
  gap: 12px;
  font-size: 12px;
  color: #475569;
}

.node.failed .node-name {
  color: #d92d20;
  font-weight: 600;
}

.node.failed .node-fill {
  background: linear-gradient(90deg, #f97066, #e5484d);
}

.node-seq {
  color: #98a2b3;
  font-variant-numeric: tabular-nums;
}

.mono {
  font-family: 'JetBrains Mono', ui-monospace, monospace;
}

.node-track {
  height: 8px;
  background: #f1f4f9;
  border-radius: 10px;
  overflow: hidden;
}

.node-fill {
  display: block;
  height: 100%;
  border-radius: 10px;
  background: linear-gradient(90deg, #93b4f7, #5d8af4);
}

.node-latency {
  text-align: right;
  font-variant-numeric: tabular-nums;
  color: #182230;
}

@media (max-width: 1180px) {
  .kpi-row,
  .grid-two {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 760px) {
  .kpi-row,
  .grid-two {
    grid-template-columns: 1fr;
  }

  .node {
    grid-template-columns: 30px 1fr 60px;
  }
}
</style>
