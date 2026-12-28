<script setup lang="ts">
/** 运行管理：异步运行任务的列表、筛选、分页与取消入口。 */
import { Search } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import { describeError } from '@/api/client'
import {
  cancelRun,
  listAgents,
  listRuns,
  type Agent,
  type RunKind,
  type RunStatus,
  type RunSummaryItem,
} from '@/api/endpoints'
import { useSessionStore } from '@/stores/session'
import { appliedSkillLabels } from '@/utils/appliedSkills'
import {
  RUN_STATUSES,
  formatDuration,
  formatTime,
  isRunActive,
  isRunCancellable,
  runStatusLabel,
  runStatusTagType,
  shortId,
} from '@/utils/runStatus'

const router = useRouter()
const session = useSessionStore()
const canOperate = computed(() => session.can('agent:invoke'))

const runs = ref<RunSummaryItem[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(20)
const loading = ref(false)
const error = ref<string | null>(null)
const cancellingId = ref<string | null>(null)

const agentId = ref<string | null>(null)
const status = ref<RunStatus | null>(null)
const kind = ref<RunKind | null>(null)
const includeEvaluation = ref(false)
/** 运行标识片段：服务端按 uuid 文本包含匹配，不需要粘贴完整 UUID。 */
const keyword = ref('')
/** 开始时间范围：按本地时间选择，提交时转 ISO，避免服务端按时区误读。 */
const timeRange = ref<[Date, Date] | null>(null)
const agents = ref<Agent[]>([])
const agentNames = ref<Record<string, string>>({})

const hasFilters = computed(() =>
  Boolean(agentId.value || status.value || kind.value || keyword.value.trim() || timeRange.value),
)
const hasActive = computed(() => runs.value.some((run) => isRunActive(run.status)))

let timer: number | null = null
/** 输入框逐字符触发，防抖后才打服务端；重置时置位以跳过这次多余加载。 */
let keywordTimer: number | null = null
let skipKeywordReload = false

function cancelKeywordReload(): void {
  if (keywordTimer !== null) {
    window.clearTimeout(keywordTimer)
    keywordTimer = null
  }
}

function scheduleRefresh(): void {
  if (timer !== null) {
    window.clearTimeout(timer)
    timer = null
  }
  if (!hasActive.value) return
  timer = window.setTimeout(() => {
    void load({ silent: true })
  }, 5000)
}

async function loadAgents(): Promise<void> {
  try {
    const pageData = await listAgents({ page_size: 100 })
    agents.value = pageData.items
    agentNames.value = Object.fromEntries(
      pageData.items.map((item) => [item.id, `${item.code} · ${item.name}`]),
    )
  } catch {
    // Agent 名称只用于展示，取不到时回落到 ID
  }
}

async function load(options: { silent?: boolean } = {}): Promise<void> {
  if (options.silent) {
    if (loading.value) return
  } else {
    loading.value = true
    error.value = null
  }
  try {
    const data = await listRuns({
      agent_id: agentId.value,
      status: status.value,
      kind: kind.value,
      q: keyword.value.trim() || null,
      exclude_evaluation: !includeEvaluation.value,
      start: timeRange.value ? timeRange.value[0].toISOString() : null,
      end: timeRange.value ? timeRange.value[1].toISOString() : null,
      page: page.value,
      page_size: pageSize.value,
    })
    runs.value = data.items
    total.value = data.total
    // 当前页被清空（如取消后重新筛选）时退回到上一页
    if (!data.items.length && data.total > 0 && page.value > 1) {
      page.value = Math.max(1, Math.ceil(data.total / pageSize.value))
      await load(options)
      return
    }
  } catch (err) {
    if (!options.silent) error.value = describeError(err)
  } finally {
    if (!options.silent) loading.value = false
    scheduleRefresh()
  }
}

function agentLabel(id: string): string {
  return agentNames.value[id] ?? shortId(id)
}

/** Worker 归属：同步调用与历史运行没有归属，用占位符而不是空串。 */
function workerLabel(row: RunSummaryItem): string {
  return row.worker_id ? shortId(row.worker_id) : '—'
}

/** Token：没有模型调用时后端返回 null，不能显示成 0。 */
function tokenLabel(row: RunSummaryItem): string {
  const input = row.input_tokens
  const output = row.output_tokens
  if (input === null || input === undefined) {
    if (output === null || output === undefined) return '—'
  }
  return String((input ?? 0) + (output ?? 0))
}

function tokenTitle(row: RunSummaryItem): string {
  const input = row.input_tokens
  const output = row.output_tokens
  if ((input === null || input === undefined) && (output === null || output === undefined)) {
    return '本次运行没有模型调用记录'
  }
  return `输入 ${input ?? 0} / 输出 ${output ?? 0}`
}

/** 版本标识：暂只展示版本短码，版本号需跨上下文解析（见变更遗留项）。 */
function versionLabel(row: RunSummaryItem): string {
  return row.agent_version_id ? shortId(row.agent_version_id) : '—'
}

function openDetail(row: RunSummaryItem): void {
  void router.push(`/runs/${row.run_id}`)
}

async function cancel(row: RunSummaryItem): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确认取消运行 ${shortId(row.run_id)}？执行中的任务会在下一个协作点停止。`,
      '取消运行',
      { type: 'warning', confirmButtonText: '取消运行', cancelButtonText: '返回' },
    )
  } catch {
    return
  }
  cancellingId.value = row.run_id
  try {
    await cancelRun(row.run_id)
    ElMessage.success('已提交取消')
    await load({ silent: true })
  } catch (err) {
    ElMessage.error(describeError(err))
    await load({ silent: true })
  } finally {
    cancellingId.value = null
  }
}

function reset(): void {
  cancelKeywordReload()
  if (keyword.value) skipKeywordReload = true
  keyword.value = ''
  agentId.value = null
  status.value = null
  kind.value = null
  includeEvaluation.value = false
  timeRange.value = null
}

/** 回车立即搜索，并取消尚未触发的防抖，避免重复请求。 */
function submitKeyword(): void {
  cancelKeywordReload()
  page.value = 1
  void load()
}

function onPageChange(next: number): void {
  page.value = next
  void load()
}

function onSizeChange(size: number): void {
  pageSize.value = size
  page.value = 1
  void load()
}

watch([agentId, status, kind, includeEvaluation, timeRange], () => {
  page.value = 1
  void load()
})

watch(keyword, () => {
  if (skipKeywordReload) {
    skipKeywordReload = false
    return
  }
  cancelKeywordReload()
  keywordTimer = window.setTimeout(() => {
    keywordTimer = null
    page.value = 1
    void load()
  }, 400)
})

onMounted(async () => {
  await Promise.all([loadAgents(), load()])
})

onUnmounted(() => {
  if (timer !== null) window.clearTimeout(timer)
  cancelKeywordReload()
})
</script>

<template>
  <div>
    <div class="page-head">
      <h2 class="page-title">运行管理</h2>
      <div class="head-actions">
        <el-input
          v-model="keyword"
          clearable
          :prefix-icon="Search"
          placeholder="按运行标识搜索"
          class="filter-search"
          @keyup.enter="submitKeyword"
        />
        <el-select
          v-model="agentId"
          clearable
          filterable
          placeholder="全部 Agent"
          class="filter"
        >
          <el-option
            v-for="item in agents"
            :key="item.id"
            :label="`${item.code} · ${item.name}`"
            :value="item.id"
          />
        </el-select>
        <el-select v-model="status" clearable placeholder="全部状态" class="filter-narrow">
          <el-option
            v-for="item in RUN_STATUSES"
            :key="item"
            :label="runStatusLabel(item)"
            :value="item"
          />
        </el-select>
        <el-select v-model="kind" clearable placeholder="全部种类" class="filter-narrow">
          <el-option label="正式调用" value="INVOKE" />
          <el-option label="预览运行" value="PREVIEW" />
        </el-select>
        <el-checkbox v-model="includeEvaluation" label="包含评估执行" />
        <el-date-picker
          v-model="timeRange"
          type="datetimerange"
          range-separator="至"
          start-placeholder="开始时间"
          end-placeholder="结束时间"
          class="filter-range"
        />
        <el-button v-if="hasFilters" @click="reset">清空筛选</el-button>
        <el-button :loading="loading" @click="load()">刷新</el-button>
      </div>
    </div>

    <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" />

    <el-card shadow="never" class="panel">
      <div class="panel-head">
        <span class="panel-title">运行任务</span>
        <span class="hint">
          {{ hasActive ? '存在进行中的任务，列表每 5 秒自动刷新' : '按开始时间倒序' }}
        </span>
      </div>

      <el-table
        v-loading="loading"
        :data="runs"
        size="small"
        row-key="run_id"
        class="run-table"
        @row-click="openDetail"
      >
        <el-table-column label="运行" min-width="150">
          <template #default="{ row }">
            <span class="mono link">{{ shortId(row.run_id) }}</span>
            <div class="hint">{{ formatTime(row.started_at) }}</div>
          </template>
        </el-table-column>
        <el-table-column label="Agent" min-width="150" show-overflow-tooltip>
          <template #default="{ row }">{{ agentLabel(row.agent_id) }}</template>
        </el-table-column>
        <el-table-column label="版本" width="100" show-overflow-tooltip>
          <template #default="{ row }">
            <span :title="row.agent_version_id ?? '未绑定版本'">{{ versionLabel(row) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="应用 Skill" min-width="140">
          <template #default="{ row }">
            <template v-if="appliedSkillLabels(row.applied_skills).length">
              <el-tag
                v-for="item in appliedSkillLabels(row.applied_skills)"
                :key="item.label"
                size="small"
                type="info"
                effect="plain"
                class="gap"
              >
                {{ item.label }}
              </el-tag>
            </template>
            <span v-else class="hint">—</span>
          </template>
        </el-table-column>
        <el-table-column label="Worker" width="110" show-overflow-tooltip>
          <template #default="{ row }">
            <span :title="row.worker_id ?? '同步调用无 Worker 归属'">{{ workerLabel(row) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="150">
          <template #default="{ row }">
            <el-tag size="small" :type="runStatusTagType(row.status)">
              {{ runStatusLabel(row.status) }}
            </el-tag>
            <el-tag v-if="row.status === 'WAITING'" size="small" type="warning" effect="plain" class="gap">
              需审批
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="环境 / 种类" width="130">
          <template #default="{ row }">
            <el-tag size="small" effect="plain">{{ row.env }}</el-tag>
            <el-tag size="small" type="info" class="gap">
              {{ row.kind === 'PREVIEW' ? '预览' : '正式' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="Token" width="90">
          <template #default="{ row }">
            <span class="mono" :title="tokenTitle(row)">{{ tokenLabel(row) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="耗时" width="90">
          <template #default="{ row }">{{ formatDuration(row.started_at, row.finished_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="120" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click.stop="openDetail(row)">详情</el-button>
            <el-button
              v-if="canOperate && isRunCancellable(row.status)"
              link
              type="danger"
              :loading="cancellingId === row.run_id"
              @click.stop="cancel(row)"
            >
              取消
            </el-button>
          </template>
        </el-table-column>
      </el-table>

      <el-empty
        v-if="!loading && !error && !runs.length"
        :description="hasFilters ? '没有符合条件的运行。' : '还没有运行记录，先发起一次调用。'"
      >
        <el-button v-if="hasFilters" @click="reset">清空筛选</el-button>
      </el-empty>

      <div v-if="total > 0" class="pager">
        <el-pagination
          :current-page="page"
          :page-size="pageSize"
          :page-sizes="[10, 20, 50]"
          :total="total"
          layout="total, sizes, prev, pager, next, jumper"
          background
          @current-change="onPageChange"
          @size-change="onSizeChange"
        />
      </div>
    </el-card>
  </div>
</template>

<style scoped>
.page-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 16px;
}

.page-head .page-title {
  margin: 0;
}

.head-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  justify-content: flex-end;
}

.filter {
  width: 220px;
}

.filter-search {
  width: 190px;
}

.filter-narrow {
  width: 140px;
}

.filter-range {
  width: 340px;
}

.panel {
  border-radius: 10px;
}

.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
}

.panel-title {
  font-weight: 600;
}

.hint {
  font-size: 12px;
  color: #6b7280;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}

.link {
  color: #3b5bdb;
  font-weight: 600;
}

.gap {
  margin-left: 4px;
}

.run-table :deep(.el-table__row) {
  cursor: pointer;
}

.pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 12px;
}
</style>
