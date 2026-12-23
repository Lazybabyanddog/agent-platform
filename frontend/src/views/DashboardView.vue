<script setup lang="ts">
/**
 * 工作台：平台今日概览。
 *
 * 数据来源：`/metrics/overview`（同一窗口算出的运行统计、状态分布与模型调用）
 * 加上 `/metrics/runs/trend`（预聚合小时桶，按本地日期归并成 7 天）与最近运行列表。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { describeError } from '@/api/client'
import {
  getRunOverview,
  getRunTrend,
  listAgents,
  listRuns,
  type RunOverview,
  type RunSummaryItem,
} from '@/api/endpoints'
import DonutChart from '@/components/charts/DonutChart.vue'
import LineChart from '@/components/charts/LineChart.vue'
import {
  RUN_STATUSES,
  RUN_STATUS_COLORS,
  formatDuration,
  formatTime,
  runStatusLabel,
  runStatusTagType,
  shortId,
} from '@/utils/runStatus'
import { formatCount, formatLatency, formatRate, formatTokens } from '@/utils/metricsFormat'
import { appliedSkillLabels } from '@/utils/appliedSkills'
import { aggregateToLocalDays, localDayWindow, recentHoursWindow, type DayBucket } from '@/utils/trendBuckets'

const router = useRouter()

const overview = ref<RunOverview | null>(null)
const trendDays = ref<DayBucket[]>([])
const recent = ref<RunSummaryItem[]>([])
const agentTotal = ref<number | null>(null)
const agentNames = ref<Record<string, string>>({})
const trendUnavailable = ref(false)
const loading = ref(false)
const error = ref<string | null>(null)

const terminalStatuses = new Set(['SUCCESS', 'FAILED', 'CANCELLED'])

const statusSegments = computed(() =>
  RUN_STATUSES.map((status) => ({
    label: runStatusLabel(status),
    value: overview.value?.status_counts?.[status] ?? 0,
    color: RUN_STATUS_COLORS[status],
  })).filter((item) => item.value > 0),
)

const trendSeries = computed(() => [
  {
    name: '运行量',
    color: '#5d8af4',
    area: true,
    values: trendDays.value.map((day) => day.total),
  },
  {
    name: '成功量',
    color: '#22a06b',
    values: trendDays.value.map((day) => day.succeeded),
  },
])

const tendencyLabels = computed(() => trendDays.value.map((day) => day.label))

const hasTrend = computed(() => trendDays.value.some((day) => day.total > 0))

const totalTokens = computed(() => (overview.value?.input_tokens ?? 0) + (overview.value?.output_tokens ?? 0))

async function load(): Promise<void> {
  loading.value = true
  error.value = null
  try {
    const window = localDayWindow()
    const trendWindow = recentHoursWindow(24 * 7)
    const [overviewData, trendData, runPage, agentPage] = await Promise.all([
      getRunOverview({ start: window.start, end: window.end }),
      getRunTrend({ start: trendWindow.start, end: trendWindow.end }),
      listRuns({ page_size: 10 }),
      listAgents({ page_size: 1 }),
    ])

    overview.value = overviewData
    // 后端会把缺失的桶补零，所以要靠 has_data 判断"真的没有预聚合数据"
    trendUnavailable.value = !trendData.has_data
    trendDays.value = trendData.has_data ? aggregateToLocalDays(trendData.points, { days: 7 }) : []
    recent.value = runPage.items
      .filter((item) => terminalStatuses.has(item.status))
      .slice(0, 5)
    agentTotal.value = agentPage.total

    // 列表里的 Agent 名称单独取一页，取不到就回落到 ID
    try {
      const agentList = await listAgents({ page_size: 100 })
      agentNames.value = Object.fromEntries(
        agentList.items.map((item) => [item.id, `${item.code} · ${item.name}`]),
      )
    } catch {
      // 名称仅用于展示
    }
  } catch (err) {
    error.value = describeError(err)
  } finally {
    loading.value = false
  }
}

function agentLabel(id: string): string {
  return agentNames.value[id] || shortId(id)
}

function openRun(row: RunSummaryItem): void {
  router.push(`/runs/${row.run_id}`)
}

onMounted(() => {
  void load()
})
</script>

<template>
  <section class="dashboard">
    <header class="page-head">
      <div>
        <h1>工作台</h1>
        <p class="subtitle">今天的运行状况、调用趋势与最近任务</p>
      </div>
      <el-button :loading="loading" @click="load">刷新</el-button>
    </header>

    <el-alert v-if="error" type="error" :closable="false" :title="error" class="gap-bottom" />

    <div class="kpi-row">
      <article class="card kpi">
        <span class="kpi-label">Agent 总数</span>
        <strong class="kpi-value">{{ agentTotal === null ? '—' : formatCount(agentTotal) }}</strong>
        <span class="kpi-hint">已注册且未归档</span>
      </article>
      <article class="card kpi">
        <span class="kpi-label">今日运行</span>
        <strong class="kpi-value">{{ formatCount(overview?.total) }}</strong>
        <span class="kpi-hint">
          终态 {{ formatCount(overview?.completed) }} · 成功 {{ formatCount(overview?.succeeded) }}
        </span>
      </article>
      <article class="card kpi">
        <span class="kpi-label">执行成功率</span>
        <strong class="kpi-value">{{ formatRate(overview?.success_rate) }}</strong>
        <span class="kpi-hint">
          失败 {{ formatCount(overview?.failed) }} · 平均耗时 {{ formatLatency(overview?.avg_latency_ms) }}
        </span>
      </article>
    </div>

    <div class="grid-two">
      <article class="card">
        <header class="card-head">
          <div>
            <h2>调用趋势</h2>
            <p class="card-hint">近 7 天运行量与成功量</p>
          </div>
        </header>
        <LineChart :series="trendSeries" :labels="tendencyLabels" :height="210">
          <template #empty>
            {{ trendUnavailable ? '暂无趋势数据，需要指标聚合任务运行' : '近 7 天暂无运行' }}
          </template>
        </LineChart>
      </article>

      <article class="card">
        <header class="card-head">
          <div>
            <h2>运行状态分布</h2>
            <p class="card-hint">今日各状态数量</p>
          </div>
        </header>
        <DonutChart
          :segments="statusSegments"
          :center-value="formatCount(overview?.total)"
          center-label="今日运行"
        >
          <template #empty>今天还没有运行</template>
        </DonutChart>
      </article>
    </div>

    <article class="card">
      <header class="card-head">
        <div>
          <h2>最近运行任务</h2>
          <p class="card-hint">最近 5 条已结束的运行</p>
        </div>
        <el-button text type="primary" @click="router.push('/runs')">查看全部</el-button>
      </header>
      <el-table v-if="recent.length" :data="recent" size="small" row-key="run_id">
        <el-table-column label="运行" min-width="120">
          <template #default="{ row }">
            <span class="mono link" @click="openRun(row)">{{ shortId(row.run_id) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="Agent" min-width="170" show-overflow-tooltip>
          <template #default="{ row }">{{ agentLabel(row.agent_id) }}</template>
        </el-table-column>
        <el-table-column label="应用 Skill" min-width="130">
          <template #default="{ row }">
            <template v-if="appliedSkillLabels(row.applied_skills).length">
              <el-tag
                v-for="item in appliedSkillLabels(row.applied_skills)"
                :key="item.label"
                size="small"
                type="info"
                effect="plain"
              >
                {{ item.label }}
              </el-tag>
            </template>
            <span v-else class="footer-hint">—</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="110">
          <template #default="{ row }">
            <el-tag size="small" :type="runStatusTagType(row.status)">
              {{ runStatusLabel(row.status) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="耗时" width="90">
          <template #default="{ row }">{{ formatDuration(row.started_at, row.finished_at) }}</template>
        </el-table-column>
        <el-table-column label="开始时间" width="150">
          <template #default="{ row }">{{ formatTime(row.started_at) }}</template>
        </el-table-column>
        <el-table-column label="" width="70">
          <template #default="{ row }">
            <el-button link type="primary" @click="openRun(row)">详情</el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-else :description="hasTrend ? '今日还没有已结束的运行' : '暂无运行记录'" />
    </article>

    <p class="footer-hint">
      今日 Token 消耗 {{ formatTokens(totalTokens) }} · 成功率分母为终态运行量，在途运行不计入
    </p>
  </section>
</template>

<style scoped>
.dashboard {
  display: grid;
  gap: 16px;
}

.page-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 12px;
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

.gap-bottom {
  margin-bottom: 4px;
}

.card {
  background: #fff;
  border: 1px solid #eef1f6;
  border-radius: 14px;
  padding: 16px 18px;
}

.kpi-row {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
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
  font-size: 26px;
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

.mono {
  font-family: 'JetBrains Mono', ui-monospace, monospace;
  font-size: 12px;
}

.link {
  color: #2f6fed;
  cursor: pointer;
}

.footer-hint {
  margin: 0;
  font-size: 11px;
  color: #98a2b3;
}

@media (max-width: 1100px) {
  .kpi-row,
  .grid-two {
    grid-template-columns: 1fr;
  }
}
</style>
