<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'

import {
  createEvaluationRun,
  cancelEvaluationRun,
  getEvaluationRun,
  listAgentVersions,
  listAgents,
  listCases,
  listDatasetVersions,
  listDatasets,
  listEvaluationRuns,
  listEvaluationUnits,
  listModels,
  listScorerVersions,
  listScorers,
  rerunEvaluationRun,
  type Agent,
  type AgentVersion,
  type Dataset,
  type DatasetCase,
  type DatasetVersion,
  type EvalRun,
  type EvalRunCreateInput,
  type EvalRunStatus,
  type Model,
  type ScorerListItem,
  type ScorerVersion,
  type UnitResult,
} from '@/api/endpoints'
import { useSessionStore } from '@/stores/session'

import {
  EVAL_RUN_STATUS_LABELS,
  FAILURE_CATEGORY_LABELS,
  UNIT_STATUS_LABELS,
  errorDetailLines,
  evalRunTagType,
  formatEvalError,
  formatTime,
} from './utils'

interface CandidateDraft {
  rowId: string
  key: string
  label: string
  mode: 'version' | 'base_override'
  agentId: string
  agent_version_id: string
  base_agent_version_id: string
  model_id: string
  prompt_version_id: string
  skill_version_ids_text: string
  input_json: string
}

const emit = defineEmits<{ (event: 'view-report', runId: string): void }>()

const router = useRouter()
const session = useSessionStore()
const canManageRun = computed(() => session.can('evaluation:run:manage'))
const canReadExecRun = computed(() => session.can('run:read'))

const TERMINAL_STATUSES = ['SUCCESS', 'FAILED', 'CANCELLED']
const FAILURE_LABEL_MAP: { key: keyof EvalRun['failure_counts']; label: string }[] = [
  { key: 'rate_limit', label: '限流失败' },
  { key: 'execution_error', label: '执行失败' },
  { key: 'scoring_error', label: '评分错误' },
  { key: 'trace_missing', label: '轨迹缺失' },
  { key: 'budget_exceeded', label: '预算未执行' },
  { key: 'cancelled', label: '已取消' },
]

/* ------------------------------ 发起表单（独立草稿，轮询不触碰） ------------------------------ */
const datasets = ref<Dataset[]>([])
const formDatasetId = ref('')
const datasetVersions = ref<DatasetVersion[]>([])
const formDatasetVersionId = ref('')

const scorers = ref<ScorerListItem[]>([])
const formScorerId = ref('')
const scorerVersions = ref<ScorerVersion[]>([])
const formScorerVersionId = ref('')

const models = ref<Model[]>([])
const agents = ref<Agent[]>([])
const agentVersionsMap = reactive<Record<string, AgentVersion[]>>({})

const candidates = ref<CandidateDraft[]>([newCandidate(1), newCandidate(2)])
const inputOverridesText = ref('{}')
const uniqueInputKeysText = ref('')
const allowMultiDiff = ref(false)
const env = ref('DEV')
const maxUnits = ref<number | null>(null)
const maxTokens = ref<number | null>(null)

const submitting = ref(false)
const submitErrors = ref<string[]>([])
const submitErrorTitle = ref('')
const diffDimensionHint = ref<string[]>([])

function newCandidate(seq: number): CandidateDraft {
  return {
    rowId: `cand-${Date.now()}-${seq}-${Math.random().toString(36).slice(2, 5)}`,
    key: `cand-${seq}`,
    label: `候选 ${seq}`,
    mode: 'base_override',
    agentId: '',
    agent_version_id: '',
    base_agent_version_id: '',
    model_id: '',
    prompt_version_id: '',
    skill_version_ids_text: '',
    input_json: '',
  }
}

function addCandidate(): void {
  candidates.value.push(newCandidate(candidates.value.length + 1))
}

function removeCandidate(index: number): void {
  if (candidates.value.length <= 2) {
    ElMessage.warning('离线对照至少需要 2 个候选')
    return
  }
  candidates.value.splice(index, 1)
}

async function ensureAgentVersions(agentId: string): Promise<void> {
  if (!agentId || agentVersionsMap[agentId]) return
  agentVersionsMap[agentId] = await listAgentVersions(agentId)
}

watch(
  () => candidates.value.map((c) => `${c.agentId}|${c.mode}`),
  (list) => {
    for (const entry of list) {
      const agentId = entry.split('|')[0]
      if (agentId) void ensureAgentVersions(agentId).catch(() => undefined)
    }
  },
)

watch(formDatasetId, async (dsId) => {
  formDatasetVersionId.value = ''
  datasetVersions.value = []
  if (!dsId) return
  try {
    datasetVersions.value = await listDatasetVersions(dsId)
    const latest = [...datasetVersions.value].sort((a, b) => b.version_no - a.version_no)[0]
    formDatasetVersionId.value = latest?.id ?? ''
  } catch (error) {
    ElMessage.error(formatEvalError(error))
  }
})

watch(formScorerId, async (scorerId) => {
  formScorerVersionId.value = ''
  scorerVersions.value = []
  if (!scorerId) return
  try {
    scorerVersions.value = await listScorerVersions(scorerId)
    const ruleVersions = scorerVersions.value.filter((v) => v.type === 'RULE')
    formScorerVersionId.value =
      [...ruleVersions].sort((a, b) => b.version_no - a.version_no)[0]?.id ?? ''
  } catch (error) {
    ElMessage.error(formatEvalError(error))
  }
})

function buildCandidateInputs(): EvalRunCreateInput['candidates'] {
  return candidates.value.map((c) => {
    const base = {
      key: c.key.trim(),
      label: c.label.trim() || null,
    }
    let extraInput: Record<string, unknown> | undefined
    if (c.input_json.trim()) {
      const parsed: unknown = JSON.parse(c.input_json)
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
        throw new Error(`候选「${c.key}」的用例变量覆盖 JSON 必须是对象 {}`)
      }
      extraInput = parsed as Record<string, unknown>
    }
    if (c.mode === 'version') {
      return { ...base, agent_version_id: c.agent_version_id }
    }
    const skillIds = c.skill_version_ids_text
      .split(/[,，\n]/)
      .map((s) => s.trim())
      .filter(Boolean)
    const overrides: Record<string, unknown> = {}
    if (c.model_id) overrides.model_id = c.model_id
    if (c.prompt_version_id.trim()) overrides.prompt_version_id = c.prompt_version_id.trim()
    if (skillIds.length) overrides.skill_version_ids = skillIds
    if (extraInput) overrides.input = extraInput
    return {
      ...base,
      base_agent_version_id: c.base_agent_version_id,
      overrides,
    }
  })
}

async function submitRun(): Promise<void> {
  if (!canManageRun.value) return
  submitErrors.value = []
  submitErrorTitle.value = ''
  diffDimensionHint.value = []

  if (!formDatasetVersionId.value || !formScorerVersionId.value) {
    submitErrorTitle.value = '请先选择数据集版本与 RULE 评分器版本'
    submitErrors.value = ['dataset_version_id 与 scorer_version_id 为必填项']
    return
  }
  if (candidates.value.length < 2) {
    submitErrorTitle.value = '至少需要 2 个候选'
    return
  }
  for (const c of candidates.value) {
    if (!c.key.trim()) {
      submitErrorTitle.value = '候选 key 不能为空'
      return
    }
    if (c.mode === 'version' && !c.agent_version_id) {
      submitErrorTitle.value = `候选「${c.key}」未选择 Agent 版本快照`
      return
    }
    if (c.mode === 'base_override' && !c.base_agent_version_id) {
      submitErrorTitle.value = `候选「${c.key}」未选择基准 Agent 版本`
      return
    }
  }

  let commonOverrides: Record<string, unknown> = {}
  try {
    const parsed: unknown = JSON.parse(inputOverridesText.value || '{}')
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
      throw new Error('公共参数 input_overrides 必须是 JSON 对象')
    }
    commonOverrides = parsed as Record<string, unknown>
  } catch (error) {
    submitErrorTitle.value = '公共参数 JSON 不合法'
    submitErrors.value = [error instanceof Error ? error.message : String(error)]
    return
  }

  let candidateInputs: EvalRunCreateInput['candidates']
  try {
    candidateInputs = buildCandidateInputs()
  } catch (error) {
    submitErrorTitle.value = '候选变量覆盖 JSON 不合法'
    submitErrors.value = [error instanceof Error ? error.message : String(error)]
    return
  }

  const uniqueKeys = uniqueInputKeysText.value
    .split(/[,，\s]+/)
    .map((s) => s.trim())
    .filter(Boolean)

  submitting.value = true
  try {
    const created = await createEvaluationRun({
      dataset_version_id: formDatasetVersionId.value,
      scorer_version_id: formScorerVersionId.value,
      candidates: candidateInputs,
      input_overrides: commonOverrides,
      unique_input_keys: uniqueKeys.length ? uniqueKeys : null,
      allow_multi_diff: allowMultiDiff.value,
      env: env.value || 'DEV',
      max_units: maxUnits.value,
      max_tokens: maxTokens.value,
    })
    ElMessage.success(`评估运行已创建：${created.id.slice(0, 8)}…`)
    // 成功后才清理提交错误提示并选中新批次；表单草稿保留以便复制发起新对照
    statusFilter.value = undefined
    await loadRuns(false)
    await selectRun(created.id)
  } catch (error) {
    // 差异维度或变量冲突失败：保留全部表单草稿并展示具体冲突清单
    submitErrorTitle.value = formatEvalError(error)
    submitErrors.value = errorDetailLines(error)
    const details = error instanceof Error ? (error as { details?: unknown[] }).details ?? [] : []
    for (const item of details) {
      const dims = (item as { diff_dimensions?: unknown }).diff_dimensions
      if (Array.isArray(dims) && dims.length) diffDimensionHint.value = dims.map(String)
    }
  } finally {
    submitting.value = false
  }
}

/* ------------------------------ 运行列表与详情轮询 ------------------------------ */
const runs = ref<EvalRun[]>([])
const runsLoading = ref(false)
const statusFilter = ref<EvalRunStatus | undefined>(undefined)

const selectedRunId = ref<string | null>(null)
const selectedRun = ref<EvalRun | null>(null)
const units = ref<UnitResult[]>([])
const unitsLoading = ref(false)
const caseKeyFilter = ref('')
const unitStatusFilter = ref('')

const filteredUnits = computed(() => {
  return units.value.filter((u) => {
    if (caseKeyFilter.value && u.case_key !== caseKeyFilter.value) return false
    if (unitStatusFilter.value && u.status !== unitStatusFilter.value) return false
    return true
  })
})

const caseKeyOptions = computed(() => Array.from(new Set(units.value.map((u) => u.case_key))))

async function loadRuns(showError = true): Promise<void> {
  try {
    runs.value = await listEvaluationRuns({ status: statusFilter.value, limit: 100 })
  } catch (error) {
    if (showError) ElMessage.error(formatEvalError(error))
  }
}

watch(statusFilter, () => {
  void loadRuns(false)
})

async function selectRun(runId: string): Promise<void> {
  selectedRunId.value = runId
  await refreshSelectedRun(true)
}

async function refreshSelectedRun(showError = false): Promise<void> {
  const runId = selectedRunId.value
  if (!runId) return
  try {
    const [detail, unitList] = await Promise.all([
      getEvaluationRun(runId),
      listEvaluationUnits(runId),
    ])
    if (selectedRunId.value !== runId) return
    selectedRun.value = detail
    units.value = unitList
  } catch (error) {
    if (showError) ElMessage.error(formatEvalError(error))
  }
}

let pollTimer: ReturnType<typeof setInterval> | null = null

function startPolling(): void {
  stopPolling()
  pollTimer = setInterval(() => {
    void (async () => {
      // 仅轮询运行列表与非终态运行详情；绝不修改表单草稿 ref
      await loadRuns(false)
      const current = selectedRun.value
      if (current && !TERMINAL_STATUSES.includes(String(current.status))) {
        await refreshSelectedRun(false)
      }
    })()
  }, 3000)
}

function stopPolling(): void {
  if (pollTimer !== null) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

onUnmounted(() => {
  stopPolling()
})

/* ------------------------------ 取消与复跑 ------------------------------ */
const actionLoading = ref(false)

async function confirmCancel(): Promise<void> {
  const run = selectedRun.value
  if (!run || !canManageRun.value) return
  try {
    await ElMessageBox.confirm(
      `确认取消评估运行 ${run.id.slice(0, 8)}…？未开始单元将被取消，在途执行将请求协作取消，已完成的有效评分保留。`,
      '取消运行二次确认',
      { type: 'warning', confirmButtonText: '确认取消运行', cancelButtonText: '返回' },
    )
  } catch {
    return
  }
  actionLoading.value = true
  try {
    await cancelEvaluationRun(run.id)
    ElMessage.success('已提交取消请求')
    await refreshSelectedRun(false)
    await loadRuns(false)
  } catch (error) {
    ElMessage.error(formatEvalError(error))
  } finally {
    actionLoading.value = false
  }
}

async function rerunCurrent(): Promise<void> {
  const run = selectedRun.value
  if (!run || !canManageRun.value) return
  actionLoading.value = true
  try {
    const created = await rerunEvaluationRun(run.id)
    ElMessage.success('已按原版本绑定与候选快照创建复跑批次')
    await loadRuns(false)
    await selectRun(created.id)
  } catch (error) {
    ElMessage.error(formatEvalError(error))
  } finally {
    actionLoading.value = false
  }
}

function goExecutionRun(executionRunId: string): void {
  if (!canReadExecRun.value) return
  void router.push(`/runs/${executionRunId}`)
}

function evidenceText(evidence: unknown[]): string {
  return JSON.stringify(evidence ?? [], null, 2)
}

function formatJson(value: unknown): string {
  return JSON.stringify(value ?? {}, null, 2)
}

onMounted(async () => {
  if (!session.can('evaluation:read')) return
  startPolling()
  try {
    const [ds, sc, m, ag] = await Promise.all([
      listDatasets(),
      listScorers(),
      listModels(),
      listAgents({ page_size: 100 }),
    ])
    datasets.value = ds
    scorers.value = sc
    models.value = m
    agents.value = ag.items
    if (ds[0]) formDatasetId.value = ds[0].id
    const ruleScorer = sc.find((s) => s.type === 'RULE') ?? sc[0]
    if (ruleScorer) formScorerId.value = ruleScorer.id
  } catch (error) {
    ElMessage.error(formatEvalError(error))
  }
  await loadRuns(false)
})
</script>

<template>
  <div class="run-panel">
    <el-card shadow="never" class="mb12">
      <template #header>
        <div class="panel-toolbar">
          <strong>发起离线对照评估</strong>
          <span v-if="!canManageRun" class="hint-text">缺少 evaluation:run:manage，仅可查看运行</span>
        </div>
      </template>
      <el-alert
        v-if="!canManageRun"
        type="info"
        :closable="false"
        title="只读模式：可查看运行列表、进度、单元评分依据与报告，不能发起、取消或复跑。"
        class="mb8"
      />
      <el-form label-width="130px" label-position="left" :disabled="!canManageRun">
        <el-row :gutter="12">
          <el-col :span="8">
            <el-form-item label="数据集" required>
              <el-select v-model="formDatasetId" placeholder="选择数据集" style="width: 100%">
                <el-option v-for="ds in datasets" :key="ds.id" :label="ds.name" :value="ds.id" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="数据集版本" required>
              <el-select v-model="formDatasetVersionId" placeholder="选择版本" style="width: 100%">
                <el-option
                  v-for="v in datasetVersions"
                  :key="v.id"
                  :label="`v${v.version_no}（验收 ${v.validation_count} / 调参 ${v.tuning_count}）`"
                  :value="v.id"
                />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="环境 env">
              <el-select v-model="env" style="width: 100%">
                <el-option label="DEV" value="DEV" />
                <el-option label="TEST" value="TEST" />
                <el-option label="PROD" value="PROD" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="评分器" required>
              <el-select v-model="formScorerId" placeholder="选择评分器" style="width: 100%">
                <el-option
                  v-for="s in scorers"
                  :key="s.id"
                  :label="`${s.name} (${s.type})`"
                  :value="s.id"
                />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="12">
            <el-form-item label="RULE 版本" required>
              <el-select v-model="formScorerVersionId" placeholder="选择 RULE 评分器版本" style="width: 100%">
                <el-option
                  v-for="v in scorerVersions"
                  :key="v.id"
                  :label="`v${v.version_no} (${v.type})`"
                  :value="v.id"
                  :disabled="v.type !== 'RULE'"
                />
              </el-select>
            </el-form-item>
          </el-col>
        </el-row>

        <el-divider content-position="left">
          对照候选（{{ candidates.length }} 个，至少 2 个）
          <el-button size="small" type="primary" link :disabled="!canManageRun" @click="addCandidate">
            + 添加候选
          </el-button>
        </el-divider>

        <div v-for="(cand, index) in candidates" :key="cand.rowId" class="candidate-box mb8">
          <div class="candidate-head">
            <strong>候选 #{{ index + 1 }}</strong>
            <el-radio-group v-model="cand.mode" size="small">
              <el-radio-button value="version">直接选 Agent 版本快照</el-radio-button>
              <el-radio-button value="base_override">基准版本 + 模型/Prompt 覆盖</el-radio-button>
            </el-radio-group>
            <el-button
              link
              type="danger"
              size="small"
              :disabled="!canManageRun || candidates.length <= 2"
              @click="removeCandidate(index)"
            >
              移除候选
            </el-button>
          </div>
          <el-row :gutter="8">
            <el-col :span="4">
              <el-input v-model="cand.key" size="small" placeholder="候选 key（唯一）" />
            </el-col>
            <el-col :span="5">
              <el-input v-model="cand.label" size="small" placeholder="展示名称" />
            </el-col>
            <el-col :span="6">
              <el-select
                v-model="cand.agentId"
                size="small"
                placeholder="选择所属 Agent 以加载版本"
                filterable
                clearable
              >
                <el-option v-for="a in agents" :key="a.id" :label="a.name" :value="a.id" />
              </el-select>
            </el-col>
            <el-col :span="9">
              <el-select
                v-if="cand.mode === 'version'"
                v-model="cand.agent_version_id"
                size="small"
                placeholder="选择 Agent 版本快照"
                style="width: 100%"
              >
                <el-option
                  v-for="v in agentVersionsMap[cand.agentId] ?? []"
                  :key="v.id"
                  :label="`v${v.version_no} (${v.id.slice(0, 8)})`"
                  :value="v.id"
                />
              </el-select>
              <el-select
                v-else
                v-model="cand.base_agent_version_id"
                size="small"
                placeholder="选择基准 Agent 版本"
                style="width: 100%"
              >
                <el-option
                  v-for="v in agentVersionsMap[cand.agentId] ?? []"
                  :key="v.id"
                  :label="`基准 v${v.version_no} (${v.id.slice(0, 8)})`"
                  :value="v.id"
                />
              </el-select>
            </el-col>
          </el-row>
          <template v-if="cand.mode === 'base_override'">
            <el-row :gutter="8" class="mt6">
              <el-col :span="8">
                <el-select
                  v-model="cand.model_id"
                  size="small"
                  placeholder="覆盖模型 model_id（可选）"
                  filterable
                  clearable
                  style="width: 100%"
                >
                  <el-option
                    v-for="m in models"
                    :key="m.id"
                    :label="`${m.model_name || m.code}`"
                    :value="m.id"
                  />
                </el-select>
              </el-col>
              <el-col :span="8">
                <el-input
                  v-model="cand.prompt_version_id"
                  size="small"
                  placeholder="覆盖 prompt_version_id（可选 UUID）"
                />
              </el-col>
              <el-col :span="8">
                <el-input
                  v-model="cand.skill_version_ids_text"
                  size="small"
                  placeholder="skill_version_ids（可选，逗号分隔 UUID）"
                />
              </el-col>
            </el-row>
          </template>
          <div class="mt6">
            <el-input
              v-model="cand.input_json"
              size="small"
              placeholder='候选级用例变量覆盖 JSON（可选），如 {"report_key":"..."}'
            />
          </div>
        </div>

        <el-row :gutter="12" class="mt8">
          <el-col :span="8">
            <el-form-item label="公共参数覆盖">
              <el-input
                v-model="inputOverridesText"
                type="textarea"
                :rows="2"
                placeholder='JSON，如 {"top_n": 3}'
              />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="唯一键注入变量">
              <el-input
                v-model="uniqueInputKeysText"
                placeholder="如 report_key（留空按规则自动处理）"
              />
            </el-form-item>
            <el-form-item label="预算上限">
              <el-input-number v-model="maxUnits" :min="1" placeholder="max_units" />
              <span class="mx6">单元 /</span>
              <el-input-number v-model="maxTokens" :min="1" placeholder="max_tokens" />
              <span class="ml4">Token</span>
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="允许多维差异">
              <el-switch v-model="allowMultiDiff" />
              <span class="hint-inline">候选存在多个维度差异时需开启</span>
            </el-form-item>
          </el-col>
        </el-row>

        <el-button
          v-if="canManageRun"
          type="primary"
          :loading="submitting"
          @click="submitRun"
        >
          发起离线评估运行
        </el-button>

        <el-alert v-if="submitErrorTitle" type="error" :closable="false" class="mt8">
          <template #title>{{ submitErrorTitle }}</template>
          <div v-if="diffDimensionHint.length" class="diff-hint">
            实际差异维度：{{ diffDimensionHint.join(', ') }}；如确认为预期多维差异，请勾选「允许多维差异」后重试。
          </div>
          <ul class="error-list">
            <li v-for="(line, idx) in submitErrors" :key="idx">{{ line }}</li>
          </ul>
        </el-alert>
      </el-form>
    </el-card>

    <el-row :gutter="12">
      <el-col :span="9" class="run-list-col">
        <div class="panel-toolbar">
          <strong>运行列表（3 秒自动轮询）</strong>
          <div>
            <el-select v-model="statusFilter" size="small" clearable placeholder="全部状态" style="width: 120px">
              <el-option
                v-for="(label, value) in EVAL_RUN_STATUS_LABELS"
                :key="value"
                :label="label"
                :value="value"
              />
            </el-select>
            <el-button size="small" class="ml4" @click="loadRuns(false)">刷新</el-button>
          </div>
        </div>
        <el-table
          v-loading="runsLoading"
          :data="runs"
          size="small"
          border
          highlight-current-row
          @row-click="(row: EvalRun) => selectRun(row.id)"
        >
          <el-table-column label="批次 ID" width="105">
            <template #default="{ row }">{{ row.id.slice(0, 8) }}</template>
          </el-table-column>
          <el-table-column label="状态" width="90">
            <template #default="{ row }">
              <el-tag size="small" :type="evalRunTagType(row.status)">
                {{ EVAL_RUN_STATUS_LABELS[row.status] ?? row.status }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="进度" min-width="110">
            <template #default="{ row }">
              {{ row.progress?.processed ?? 0 }} / {{ row.progress?.total ?? 0 }}
            </template>
          </el-table-column>
          <el-table-column label="来源" width="80">
            <template #default="{ row }">
              <el-tag v-if="row.source_run_id" size="small" type="warning">复跑</el-tag>
              <span v-else class="hint-text">原始</span>
            </template>
          </el-table-column>
          <el-table-column label="创建时间" width="165">
            <template #default="{ row }">{{ formatTime(row.created_at) }}</template>
          </el-table-column>
        </el-table>
      </el-col>

      <el-col :span="15" class="run-detail-col">
        <template v-if="selectedRun">
          <div class="panel-toolbar wrap">
            <div>
              <strong>运行 {{ selectedRun.id.slice(0, 8) }}…</strong>
              <el-tag size="small" class="ml6" :type="evalRunTagType(selectedRun.status)">
                {{ EVAL_RUN_STATUS_LABELS[selectedRun.status] ?? selectedRun.status }}
              </el-tag>
              <el-tag v-if="selectedRun.source_run_id" size="small" type="warning" class="ml6">
                复跑自 {{ selectedRun.source_run_id.slice(0, 8) }}
              </el-tag>
              <span v-if="selectedRun.cancel_requested_at" class="cancel-tag">已请求取消</span>
            </div>
            <div class="toolbar-buttons">
              <el-button
                v-if="canManageRun && selectedRun.can_cancel"
                size="small"
                type="danger"
                plain
                :loading="actionLoading"
                @click="confirmCancel"
              >
                取消
              </el-button>
              <el-button
                v-if="selectedRun.can_rerun"
                size="small"
                type="primary"
                plain
                :loading="actionLoading"
                :disabled="!canManageRun"
                @click="rerunCurrent"
              >
                复跑
              </el-button>
              <el-button size="small" type="success" @click="emit('view-report', selectedRun.id)">
                查看报告
              </el-button>
            </div>
          </div>

          <el-descriptions :column="3" size="small" border class="mb8">
            <el-descriptions-item label="单元总数">{{ selectedRun.progress.total }}</el-descriptions-item>
            <el-descriptions-item label="已处理">
              {{ selectedRun.progress.processed }}（完成 {{ selectedRun.progress.completed }} / 失败
              {{ selectedRun.progress.failed }}）
            </el-descriptions-item>
            <el-descriptions-item label="进行中">
              待执行 {{ selectedRun.progress.pending }} / 执行 {{ selectedRun.progress.executing }} /
              评分 {{ selectedRun.progress.scoring }}
            </el-descriptions-item>
            <el-descriptions-item label="差异维度" :span="2">
              {{ selectedRun.diff_dimensions.join(', ') || '—' }}
              {{ selectedRun.allow_multi_diff ? '（已允许多维差异）' : '' }}
            </el-descriptions-item>
            <el-descriptions-item label="预算">
              units={{ selectedRun.max_units ?? '不限' }} / tokens={{ selectedRun.max_tokens ?? '不限' }}
            </el-descriptions-item>
            <el-descriptions-item
              v-for="item in FAILURE_LABEL_MAP"
              :key="item.key"
              :label="item.label"
            >
              {{ selectedRun.failure_counts[item.key] ?? 0 }}
            </el-descriptions-item>
          </el-descriptions>
          <div v-if="selectedRun.coordinator_hint" class="hint-text mb8">
            {{ selectedRun.coordinator_hint }}
          </div>

          <div class="panel-toolbar">
            <strong>单元结果（{{ filteredUnits.length }} / {{ units.length }}）</strong>
            <div>
              <el-select v-model="caseKeyFilter" size="small" clearable filterable placeholder="按用例筛选" style="width: 150px">
                <el-option v-for="k in caseKeyOptions" :key="k" :label="k" :value="k" />
              </el-select>
              <el-select v-model="unitStatusFilter" size="small" clearable placeholder="按状态筛选" style="width: 130px; margin-left: 6px">
                <el-option v-for="(label, val) in UNIT_STATUS_LABELS" :key="val" :label="label" :value="val" />
              </el-select>
              <el-button size="small" class="ml4" @click="refreshSelectedRun(true)">刷新</el-button>
            </div>
          </div>

          <el-table v-loading="unitsLoading" :data="filteredUnits" size="small" border max-height="520">
            <el-table-column type="expand">
              <template #default="{ row }">
                <div class="unit-expand">
                  <div class="expand-block">
                    <strong>输入（含唯一键注入）</strong>
                    <pre class="pre-box">{{ formatJson(row.input_values) }}</pre>
                  </div>
                  <div class="expand-block">
                    <strong>期望行为</strong>
                    <pre class="pre-box">{{ row.expected_behavior || '—' }}</pre>
                  </div>
                  <div class="expand-block">
                    <strong>被评正文（{{ row.output_source?.type ?? '—' }}）</strong>
                    <pre class="pre-box">{{ row.actual_output ?? '—' }}</pre>
                  </div>
                  <div class="expand-block">
                    <strong>逐项评分依据 evidence</strong>
                    <pre class="pre-box">{{ evidenceText(row.evidence) }}</pre>
                  </div>
                  <div class="expand-block">
                    <strong>错误 / 输出配置</strong>
                    <pre class="pre-box">{{ formatJson({ error: row.error, output_source: row.output_source }) }}</pre>
                    <div v-if="canReadExecRun && row.execution_run_id" class="mt6">
                      <el-button
                        size="small"
                        link
                        type="primary"
                        @click="goExecutionRun(row.execution_run_id)"
                      >
                        跳转执行详情（{{ row.execution_run_id.slice(0, 8) }}… / trace {{ row.trace_id }}）
                      </el-button>
                    </div>
                  </div>
                </div>
              </template>
            </el-table-column>
            <el-table-column prop="candidate_key" label="候选" width="85" />
            <el-table-column prop="case_key" label="用例" min-width="110" show-overflow-tooltip />
            <el-table-column label="状态" width="90">
              <template #default="{ row }">
                {{ UNIT_STATUS_LABELS[row.status] ?? row.status }}
              </template>
            </el-table-column>
            <el-table-column label="判定 / 分数" width="120">
              <template #default="{ row }">
                <template v-if="row.verdict_status === 'VALID'">
                  <el-tag size="small" :type="row.passed ? 'success' : 'danger'">
                    {{ row.passed ? '通过' : '未通过' }}
                  </el-tag>
                  {{ row.score ?? '—' }}
                </template>
                <span v-else>{{ row.verdict_status ?? '—' }}</span>
              </template>
            </el-table-column>
            <el-table-column label="失败分类" width="105">
              <template #default="{ row }">
                {{ row.failure_category ? (FAILURE_CATEGORY_LABELS[row.failure_category] ?? row.failure_category) : '—' }}
              </template>
            </el-table-column>
          </el-table>
        </template>
        <el-empty v-else description="选择左侧运行批次查看详情与单元结果" />
      </el-col>
    </el-row>
  </div>
</template>

<style scoped>
.mb12 {
  margin-bottom: 12px;
}
.mb8 {
  margin-bottom: 8px;
}
.mt8 {
  margin-top: 8px;
}
.mt6 {
  margin-top: 6px;
}
.ml6 {
  margin-left: 6px;
}
.ml4 {
  margin-left: 4px;
}
.mx6 {
  margin: 0 6px;
  font-size: 12px;
}
.ml4 {
  margin-left: 4px;
}
.panel-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
  gap: 8px;
}
.panel-toolbar.wrap {
  flex-wrap: wrap;
}
.toolbar-buttons {
  display: flex;
  gap: 6px;
}
.candidate-box {
  border: 1px solid #e5e7eb;
  border-radius: 6px;
  padding: 8px 10px;
  background: #fafbfc;
}
.candidate-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 6px;
  gap: 8px;
}
.hint-text {
  font-size: 12px;
  color: #6b7280;
}
.hint-inline {
  font-size: 12px;
  color: #6b7280;
  margin-left: 8px;
}
.cancel-tag {
  color: #b88230;
  font-size: 12px;
  margin-left: 8px;
}
.diff-hint {
  margin: 6px 0;
  font-size: 12px;
}
.error-list {
  margin: 4px 0 0;
  padding-left: 18px;
}
.unit-expand {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
  padding: 6px;
}
.expand-block {
  font-size: 12px;
}
.pre-box {
  background: #f8fafc;
  border: 1px solid #e5e7eb;
  border-radius: 4px;
  padding: 6px 8px;
  margin: 4px 0;
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 180px;
  overflow: auto;
}
</style>
