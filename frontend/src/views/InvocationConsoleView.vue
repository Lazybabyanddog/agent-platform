<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'

import { ApiError, describeError } from '@/api/client'
import {
  ENVIRONMENTS,
  getAgent,
  getAgentVersion,
  getPointer,
  getRunTrace,
  invokeAgent,
  listAgentVersions,
  listAgents,
  listRuns,
  type Agent,
  type AgentPointer,
  type AgentVersion,
  type Environment,
  type InvokeResponse,
  type RunSummaryItem,
  type RunTrace,
} from '@/api/endpoints'
import VariableForm from '@/components/agent/VariableForm.vue'
import TraceTimeline from '@/components/agent/TraceTimeline.vue'
import { appliedSkillLabels } from '@/utils/appliedSkills'
import {
  buildInvocationInput,
  initialValue,
  variableFieldName,
  variablesFromSnapshot,
  type InvocationVariable,
} from '@/utils/invocation'

const route = useRoute()
const router = useRouter()

const RUN_PAGE_SIZE = 20

const AGENT_PAGE_SIZE = 100

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function normalizeEnv(value: unknown): Environment {
  return typeof value === 'string' && (ENVIRONMENTS as string[]).includes(value)
    ? (value as Environment)
    : 'DEV'
}

const agentId = ref(String(route.params.agentId ?? ''))
const env = ref<Environment>(normalizeEnv(route.query.env))

const agents = ref<Agent[]>([])
const agent = ref<Agent | null>(null)
const pointer = ref<AgentPointer | null>(null)
const version = ref<AgentVersion | null>(null)
const versions = ref<AgentVersion[]>([])
const variables = ref<InvocationVariable[]>([])
const unpublished = ref(false)
const loadingScope = ref(false)
const scopeError = ref<string | null>(null)

const values = reactive<Record<string, string>>({})
const fieldErrors = reactive<Record<string, string>>({})
const running = ref(false)
const result = ref<InvokeResponse | null>(null)
const invokeError = ref<string | null>(null)

const runs = ref<RunSummaryItem[]>([])
const runTotal = ref(0)
const runPage = ref(1)
const runsLoading = ref(false)
const runsLoadingMore = ref(false)
const runsError = ref<string | null>(null)
let runsToken = 0

const selectedRunId = ref<string | null>(null)
const trace = ref<RunTrace | null>(null)
const traceLoading = ref(false)
const traceError = ref<string | null>(null)
let traceToken = 0

const agentOptions = computed(() => agents.value.map((item) => ({
  value: item.id,
  label: `${item.name} · ${item.code}`,
})))

const versionNoById = computed(() => {
  const map = new Map<string, number>()
  for (const item of versions.value) map.set(item.id, item.version_no)
  return map
})

function short(value: string | null | undefined): string {
  if (!value) return '—'
  return value.length > 8 ? `${value.slice(0, 8)}…` : value
}

function formatTime(value: string | null | undefined): string {
  if (!value) return '—'
  const at = new Date(value)
  if (Number.isNaN(at.getTime())) return value
  return at.toLocaleString('zh-CN', { hour12: false })
}

/** 连续几次改查询时，`route.query` 尚未随 replace 更新，用覆盖层承接上一次结果。 */
let queryOverlay: Record<string, string> | null = null

function baseQuery(): Record<string, string> {
  const query: Record<string, string> = {}
  for (const [key, value] of Object.entries(route.query)) {
    if (typeof value === 'string' && value !== '') query[key] = value
  }
  return queryOverlay ? { ...query, ...queryOverlay } : query
}

function syncQuery(patch: Record<string, string | null>): void {
  const query = baseQuery()
  for (const [key, value] of Object.entries(patch)) {
    if (value === null || value === '') delete query[key]
    else query[key] = value
  }
  queryOverlay = query
  void router.replace({ query }).finally(() => {
    if (queryOverlay === query) queryOverlay = null
  })
}

async function loadAgents(): Promise<void> {
  try {
    const page = await listAgents({ page: 1, page_size: AGENT_PAGE_SIZE })
    agents.value = page.items
  } catch {
    agents.value = []
  }
}

function seedValues(): void {
  const declared = new Set(variables.value.map((variable) => variable.name))
  for (const variable of variables.value) {
    if (values[variable.name] === undefined) values[variable.name] = initialValue(variable)
  }
  for (const key of Object.keys(values)) if (!declared.has(key)) delete values[key]
  for (const key of Object.keys(fieldErrors)) if (!declared.has(key)) delete fieldErrors[key]
}

function clearOutcome(preserveRun: boolean): void {
  result.value = null
  invokeError.value = null
  trace.value = null
  traceError.value = null
  selectedRunId.value = null
  if (!preserveRun) syncQuery({ run: null })
}

async function loadScope(): Promise<void> {
  const id = agentId.value
  if (!id) {
    scopeError.value = '未指定要试调的 Agent'
    return
  }

  loadingScope.value = true
  scopeError.value = null
  unpublished.value = false
  pointer.value = null
  version.value = null
  variables.value = []

  try {
    agent.value = await getAgent(id)
  } catch (error) {
    agent.value = null
    scopeError.value = describeError(error)
    loadingScope.value = false
    return
  }

  try {
    versions.value = await listAgentVersions(id)
  } catch {
    versions.value = []
  }

  try {
    pointer.value = await getPointer(id, env.value)
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) {
      unpublished.value = true
    } else {
      scopeError.value = describeError(error)
    }
  }

  if (pointer.value) {
    try {
      version.value = await getAgentVersion(pointer.value.agent_version_id)
      variables.value = variablesFromSnapshot(version.value.snapshot)
      seedValues()
    } catch (error) {
      scopeError.value = describeError(error)
      version.value = null
      variables.value = []
    }
  }

  loadingScope.value = false
}

async function loadRuns(reset: boolean): Promise<void> {
  if (!agentId.value) return
  const token = ++runsToken
  if (reset) {
    runPage.value = 1
    runsLoading.value = true
    runsError.value = null
  } else {
    runsLoadingMore.value = true
  }

  try {
    const page = await listRuns({
      agent_id: agentId.value,
      kind: 'INVOKE',
      page: runPage.value,
      page_size: RUN_PAGE_SIZE,
    })
    if (token !== runsToken) return
    if (reset) {
      runs.value = page.items
    } else {
      const seen = new Set(runs.value.map((item) => item.run_id))
      runs.value = [...runs.value, ...page.items.filter((item) => !seen.has(item.run_id))]
    }
    runTotal.value = page.total
  } catch (error) {
    if (token === runsToken) runsError.value = describeError(error)
  } finally {
    if (token === runsToken) {
      runsLoading.value = false
      runsLoadingMore.value = false
    }
  }
}

async function loadMoreRuns(): Promise<void> {
  if (runsLoading.value || runsLoadingMore.value) return
  if (runs.value.length >= runTotal.value) return
  runPage.value += 1
  await loadRuns(false)
}

async function loadTrace(runId: string): Promise<void> {
  const token = ++traceToken
  selectedRunId.value = runId
  traceLoading.value = true
  traceError.value = null
  try {
    const data = await getRunTrace(runId)
    if (token !== traceToken) return
    trace.value = data
  } catch (error) {
    if (token === traceToken) {
      trace.value = null
      traceError.value = describeError(error)
    }
  } finally {
    if (token === traceToken) traceLoading.value = false
  }
}

async function reload(preserveRun = false): Promise<void> {
  clearOutcome(preserveRun)
  await loadScope()
  await loadRuns(true)
}

function onValueUpdate(name: string, value: string): void {
  values[name] = value
  if (fieldErrors[name]) delete fieldErrors[name]
}

function applyFieldErrors(errors: Record<string, string>): void {
  for (const key of Object.keys(fieldErrors)) delete fieldErrors[key]
  Object.assign(fieldErrors, errors)
}

function errorMessage(error: unknown): string {
  if (isRecord(error)) {
    const message = error.message
    if (typeof message === 'string' && message) return message
    const code = error.code
    if (typeof code === 'string' && code) return code
  }
  return '执行失败'
}

async function submit(): Promise<void> {
  if (running.value || !pointer.value) return
  const id = agentId.value
  if (!id) return

  const { input, errors } = buildInvocationInput(variables.value, values)
  applyFieldErrors(errors)
  if (Object.keys(errors).length > 0) {
    ElMessage.warning('请先修正输入项')
    return
  }

  running.value = true
  invokeError.value = null

  try {
    const response = await invokeAgent(id, { env: env.value, input })
    result.value = response
    if (response.status === 'FAILED') {
      ElMessage.warning(errorMessage(response.error))
    } else {
      ElMessage.success('调用完成')
    }
    syncQuery({ run: response.run_id })
    await loadRuns(true)
    await loadTrace(response.run_id)
  } catch (error) {
    result.value = null
    if (error instanceof ApiError && error.code === 'VALIDATION_FAILED') {
      const mapped: Record<string, string> = {}
      const unmapped: string[] = []
      const declared = new Set(variables.value.map((variable) => variable.name))
      for (const detail of error.details) {
        const name = variableFieldName(detail.field)
        if (name && declared.has(name)) {
          mapped[name] = detail.reason ?? '校验未通过'
        } else {
          const text = [detail.field, detail.reason].filter(Boolean).join(': ')
          if (text) unmapped.push(text)
        }
      }
      applyFieldErrors(mapped)
      invokeError.value = unmapped.length
        ? `服务端拒绝本次输入：${unmapped.join('；')}`
        : '输入未通过服务端校验，已标出对应字段'
    } else {
      invokeError.value = describeError(error)
    }
  } finally {
    running.value = false
  }
}

function runVersionNo(row: RunSummaryItem): string {
  if (!row.agent_version_id) return '—'
  const versionNo = versionNoById.value.get(row.agent_version_id)
  return versionNo === undefined ? '—' : `v${versionNo}`
}

function runLatency(row: RunSummaryItem): string {
  if (!row.finished_at) return '—'
  const started = Date.parse(row.started_at)
  const finished = Date.parse(row.finished_at)
  if (!Number.isFinite(started) || !Number.isFinite(finished)) return '—'
  return `${Math.max(0, finished - started)}ms`
}

function runStatusType(status: string): 'success' | 'danger' | 'info' {
  if (status === 'SUCCESS') return 'success'
  if (status === 'FAILED') return 'danger'
  return 'info'
}

function runRowClass({ row }: { row: RunSummaryItem }): string {
  return row.run_id === selectedRunId.value ? 'run-selected' : ''
}

function selectRun(row: RunSummaryItem): void {
  syncQuery({ run: row.run_id })
  void loadTrace(row.run_id)
}

function onAgentChange(value: string): void {
  if (!value || value === agentId.value) return
  void router.replace({ name: 'agent-invoke', params: { agentId: value }, query: baseQuery() })
}

watch(agentId, (value) => {
  if (value && String(route.params.agentId ?? '') !== value) {
    void router.replace({ name: 'agent-invoke', params: { agentId: value }, query: baseQuery() })
  }
})

watch(
  () => route.params.agentId,
  (value) => {
    const next = String(value ?? '')
    if (next && next !== agentId.value) agentId.value = next
  },
)

watch(env, (value) => {
  syncQuery({ env: value })
})

watch([agentId, env], () => {
  void reload()
})

onMounted(async () => {
  await loadAgents()
  const initialRun = typeof route.query.run === 'string' ? route.query.run : ''
  await reload(Boolean(initialRun))
  if (initialRun && !scopeError.value) await loadTrace(initialRun)
})
</script>

<template>
  <div class="invocation-page">
    <div class="page-head">
      <div class="head-main">
        <el-button link type="primary" class="back" @click="router.push('/agents')">
          ← 返回 Agent 管理
        </el-button>
        <h2 class="page-title">试调</h2>
        <span v-if="agent" class="agent-chip">{{ agent.name }} · {{ agent.code }}</span>
      </div>
      <div class="head-actions">
        <el-select
          :model-value="agentId"
          filterable
          placeholder="选择 Agent"
          class="agent-select"
          @update:model-value="onAgentChange"
        >
          <el-option
            v-for="option in agentOptions"
            :key="option.value"
            :label="option.label"
            :value="option.value"
          />
        </el-select>
        <el-radio-group v-model="env" size="default">
          <el-radio-button v-for="item in ENVIRONMENTS" :key="item" :value="item">
            {{ item }}
          </el-radio-button>
        </el-radio-group>
        <el-button :loading="loadingScope" @click="reload()">刷新</el-button>
      </div>
    </div>

    <el-alert
      v-if="scopeError"
      :title="scopeError"
      type="error"
      show-icon
      :closable="false"
      class="alert-block"
    />

    <el-card v-loading="loadingScope" shadow="never" class="panel">
      <template #header>
        <div class="panel-head">
          <span class="panel-title">发布版本</span>
          <span class="page-hint">{{ env }} 环境的发布指针决定本次执行快照</span>
        </div>
      </template>

      <div v-if="pointer" class="pointer-row">
        <el-tag type="success" effect="plain">v{{ pointer.version_no }}</el-tag>
        <span class="mono" :title="pointer.release_id">release {{ short(pointer.release_id) }}</span>
        <span class="mono" :title="version?.config_hash ?? ''">
          config_hash {{ short(version?.config_hash) }}
        </span>
        <span class="page-hint">发布于 {{ formatTime(pointer.updated_at) }}</span>
      </div>

      <el-alert
        v-else-if="unpublished"
        type="warning"
        show-icon
        :closable="false"
        :title="`${env} 环境尚未发布，无法试调。`"
      >
        <el-button link type="primary" @click="router.push('/releases')">前往发布</el-button>
      </el-alert>

      <span v-else class="page-hint">选择 Agent 与环境后解析发布版本。</span>
    </el-card>

    <el-card v-if="pointer" shadow="never" class="panel">
      <template #header>
        <div class="panel-head">
          <span class="panel-title">输入</span>
          <span class="page-hint">来自 v{{ pointer.version_no }} 绑定的 Prompt 变量声明</span>
        </div>
      </template>

      <VariableForm
        v-if="variables.length"
        :variables="variables"
        :values="values"
        :errors="fieldErrors"
        :disabled="running"
        @update="onValueUpdate"
      />
      <el-alert
        v-else
        type="info"
        show-icon
        :closable="false"
        title="该版本未声明输入变量，可直接发起调用。"
      />

      <div class="call-row">
        <span class="page-hint">只提交 env 与输入，不携带模型 / Prompt / 工具引用。</span>
        <el-button type="primary" :loading="running" :disabled="running" @click="submit">
          发起调用
        </el-button>
      </div>
    </el-card>

    <el-card v-if="result || invokeError" shadow="never" class="panel">
      <template #header>
        <div class="panel-head">
          <span class="panel-title">结果</span>
          <span v-if="pointer" class="page-hint">
            按 v{{ pointer.version_no }} · {{ env }} 执行
          </span>
        </div>
      </template>

      <template v-if="result">
        <div class="result-head">
          <el-tag :type="result.status === 'SUCCESS' ? 'success' : 'danger'">
            {{ result.status }}
          </el-tag>
          <span class="result-meta">步骤 {{ result.usage.steps }}</span>
          <span class="result-meta">tokens {{ result.usage.tokens }}</span>
          <span class="mono hint-text" :title="result.run_id">run {{ short(result.run_id) }}</span>
          <span class="mono hint-text" :title="result.trace_id">trace {{ short(result.trace_id) }}</span>
        </div>

        <div v-if="result.output" class="result-output">{{ result.output }}</div>
        <el-alert
          v-else-if="result.status !== 'SUCCESS'"
          type="error"
          show-icon
          :closable="false"
          :title="errorMessage(result.error)"
        />
      </template>

      <el-alert
        v-if="invokeError"
        type="error"
        show-icon
        :closable="false"
        :title="invokeError"
        class="alert-block"
      />
    </el-card>

    <el-card shadow="never" class="panel">
      <template #header>
        <div class="panel-head">
          <span class="panel-title">执行解剖</span>
          <span class="page-hint">
            <template v-if="selectedRunId">run {{ short(selectedRunId) }} · </template>
            模型与工具调用按时间合并；展开可看脱敏正文
          </span>
        </div>
      </template>

      <TraceTimeline :trace="trace" :loading="traceLoading" :error="traceError" />
    </el-card>

    <el-card shadow="never" class="panel">
      <template #header>
        <div class="panel-head">
          <span class="panel-title">最近正式运行</span>
          <span class="page-hint">仅 INVOKE，预览运行不在此列</span>
        </div>
      </template>

      <el-alert
        v-if="runsError"
        :title="runsError"
        type="error"
        show-icon
        :closable="false"
        class="alert-block"
      />

      <el-table
        v-loading="runsLoading"
        :data="runs"
        size="small"
        :row-class-name="runRowClass"
        class="run-table"
        @row-click="selectRun"
      >
        <el-table-column label="开始时间" min-width="160">
          <template #default="{ row }">{{ formatTime(row.started_at) }}</template>
        </el-table-column>
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag size="small" :type="runStatusType(row.status)">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="版本" width="80">
          <template #default="{ row }">{{ runVersionNo(row) }}</template>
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
              >
                {{ item.label }}
              </el-tag>
            </template>
            <span v-else class="page-hint">—</span>
          </template>
        </el-table-column>
        <el-table-column label="耗时" width="90">
          <template #default="{ row }">{{ runLatency(row) }}</template>
        </el-table-column>
        <el-table-column label="Run" min-width="120">
          <template #default="{ row }">
            <span class="mono" :title="row.run_id">{{ short(row.run_id) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="" width="90">
          <template #default="{ row }">
            <el-button
              link
              type="primary"
              size="small"
              @click.stop="selectRun(row)"
            >
              查看解剖
            </el-button>
          </template>
        </el-table-column>
      </el-table>

      <div v-if="runs.length < runTotal" class="load-more">
        <el-button :loading="runsLoadingMore" @click="loadMoreRuns">
          加载更多（{{ runs.length }} / {{ runTotal }}）
        </el-button>
      </div>
      <el-empty
        v-else-if="!runs.length && !runsLoading"
        description="该 Agent 还没有正式运行记录"
        :image-size="56"
      />
    </el-card>
  </div>
</template>

<style scoped>
.invocation-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.page-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.head-main {
  display: flex;
  align-items: center;
  gap: 10px;
}

.back {
  font-size: 12px;
}

.page-title {
  margin: 0;
  font-size: 18px;
  font-weight: 600;
}

.agent-chip {
  font-size: 12px;
  color: #3b5bdb;
  background: #eef2ff;
  border-radius: 999px;
  padding: 2px 10px;
}

.head-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.agent-select {
  width: 240px;
}

.panel {
  border-radius: 10px;
}

.panel-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  flex-wrap: wrap;
}

.panel-title {
  font-size: 13px;
  font-weight: 600;
  color: #1f2430;
}

.pointer-row {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  font-size: 12px;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  color: #1f2430;
}

.call-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px solid #eef1f6;
}

.result-head {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.result-meta {
  font-size: 12px;
  color: #1f2430;
}

.hint-text {
  color: #6b7280;
}

.result-output {
  margin-top: 10px;
  padding: 12px;
  border-radius: 8px;
  background: #f7f9fc;
  font-size: 13px;
  line-height: 1.7;
  white-space: pre-wrap;
  word-break: break-word;
}

.alert-block {
  margin-top: 10px;
}

.run-table {
  width: 100%;
}

.run-table :deep(.run-selected) {
  background: #f2f6ff;
}

.load-more {
  margin-top: 10px;
  text-align: center;
}

@media (max-width: 720px) {
  .agent-select {
    width: 100%;
  }
}
</style>
