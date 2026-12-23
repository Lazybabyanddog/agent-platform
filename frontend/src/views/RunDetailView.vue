<script setup lang="ts">
/** 运行详情：任务信息、执行链路拓扑、取消与等待人工输入的审批入口。 */
import { ElMessage } from 'element-plus'
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { describeError } from '@/api/client'
import {
  cancelRun,
  getRun,
  getRunTrace,
  resumeRun,
  type RunDetail,
  type RunTrace,
} from '@/api/endpoints'
import RunTraceTree from '@/components/run/RunTraceTree.vue'
import JsonBlock from '@/components/JsonBlock.vue'
import { useSessionStore } from '@/stores/session'
import { appliedSkillLabels } from '@/utils/appliedSkills'
import {
  formatDuration,
  formatTime,
  isRunActive,
  isRunCancellable,
  runStatusLabel,
  runStatusTagType,
  shortId,
} from '@/utils/runStatus'

const route = useRoute()
const router = useRouter()
const session = useSessionStore()
const canOperate = computed(() => session.can('agent:invoke'))

const runId = computed(() => String(route.params.runId ?? ''))
const run = ref<RunDetail | null>(null)
const trace = ref<RunTrace | null>(null)
const loading = ref(false)
const traceLoading = ref(false)
const error = ref<string | null>(null)
const traceError = ref<string | null>(null)
const cancelling = ref(false)
const resuming = ref(false)

let timer: number | null = null

const status = computed(() => run.value?.status ?? '')
const appliedSkills = computed(() => appliedSkillLabels(run.value?.applied_skills))
const isWaiting = computed(() => status.value === 'WAITING')
const interruptPayload = computed<Record<string, unknown> | null>(() => {
  const raw = run.value?.error
  if (!raw || typeof raw !== 'object') return null
  const payload = (raw as Record<string, unknown>).interrupt
  return typeof payload === 'object' && payload !== null && !Array.isArray(payload)
    ? (payload as Record<string, unknown>)
    : null
})

/** 暂停点可以自带说明文字；按常见约定挑一个字段展示，缺失则回落到提示语。 */
const waitingHint = computed(() => {
  const payload = interruptPayload.value
  if (!payload) return '该任务已暂停，等待人工决策后继续执行。'
  for (const key of ['message', 'reason', 'question', 'prompt', 'title', 'description', 'summary']) {
    const value = payload[key]
    if (typeof value === 'string' && value.trim()) return value
  }
  return '该任务已暂停，等待人工决策后继续执行。'
})

const errorPayload = computed(() => {
  const raw = run.value?.error
  if (!raw || typeof raw !== 'object') return raw ?? null
  const record = raw as Record<string, unknown>
  if (record.code === 'WAITING') return null
  return record
})

const decision = ref<'approve' | 'reject' | 'input'>('approve')
const decisionNote = ref('')
const extraInput = ref('')

async function loadRun(options: { silent?: boolean } = {}): Promise<void> {
  if (!options.silent) {
    loading.value = true
    error.value = null
  }
  try {
    run.value = await getRun(runId.value)
  } catch (err) {
    if (!options.silent) error.value = describeError(err)
  } finally {
    if (!options.silent) loading.value = false
  }
}

async function loadTrace(options: { silent?: boolean } = {}): Promise<void> {
  if (!options.silent) {
    traceLoading.value = true
    traceError.value = null
  }
  try {
    trace.value = await getRunTrace(runId.value)
  } catch (err) {
    if (!options.silent) traceError.value = describeError(err)
  } finally {
    if (!options.silent) traceLoading.value = false
  }
}

async function refreshAll(options: { silent?: boolean } = {}): Promise<void> {
  await Promise.all([loadRun(options), loadTrace(options)])
}

function scheduleRefresh(): void {
  if (timer !== null) {
    window.clearTimeout(timer)
    timer = null
  }
  if (!run.value || !isRunActive(run.value.status)) return
  timer = window.setTimeout(() => {
    void refreshAll({ silent: true }).then(scheduleRefresh)
  }, 5000)
}

async function cancel(): Promise<void> {
  if (!run.value) return
  cancelling.value = true
  try {
    run.value = await cancelRun(run.value.run_id)
    ElMessage.success('已提交取消')
    await refreshAll({ silent: true })
  } catch (err) {
    ElMessage.error(describeError(err))
  } finally {
    cancelling.value = false
    scheduleRefresh()
  }
}

/** 三种决策收敛成同一个 `resume_value`：通过/拒绝带决策标记，补充输入直接用 JSON 对象。 */
function buildResumeValue(): Record<string, unknown> | null {
  if (decision.value === 'approve') return { decision: 'approve', approved: true }
  if (decision.value === 'reject') {
    const note = decisionNote.value.trim()
    return { decision: 'reject', approved: false, ...(note ? { note } : {}) }
  }
  const text = extraInput.value.trim()
  if (!text) {
    ElMessage.warning('补充输入不能为空')
    return null
  }
  let parsed: unknown
  try {
    parsed = JSON.parse(text)
  } catch {
    ElMessage.error('补充输入需要是合法的 JSON 对象')
    return null
  }
  if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
    ElMessage.error('补充输入需要是 JSON 对象')
    return null
  }
  return { decision: 'input', input: parsed, ...(parsed as Record<string, unknown>) }
}

async function submitResume(): Promise<void> {
  if (!run.value) return
  const resumeValue = buildResumeValue()
  if (!resumeValue) return
  resuming.value = true
  try {
    run.value = await resumeRun(run.value.run_id, { resume_value: resumeValue })
    ElMessage.success('已提交决策，任务继续执行')
    decisionNote.value = ''
    extraInput.value = ''
    await refreshAll({ silent: true })
  } catch (err) {
    ElMessage.error(describeError(err))
  } finally {
    resuming.value = false
    scheduleRefresh()
  }
}

function goBack(): void {
  void router.push('/runs')
}

function outputText(value: unknown): string {
  if (value === null || value === undefined) return ''
  if (typeof value === 'string') return value
  return JSON.stringify(value, null, 2)
}

watch(runId, () => {
  run.value = null
  trace.value = null
  decision.value = 'approve'
  decisionNote.value = ''
  extraInput.value = ''
  void refreshAll().then(scheduleRefresh)
})

onMounted(async () => {
  await refreshAll()
  scheduleRefresh()
})

onUnmounted(() => {
  if (timer !== null) window.clearTimeout(timer)
})
</script>

<template>
  <div>
    <div class="page-head">
      <div class="title-group">
        <el-button link @click="goBack">← 运行列表</el-button>
        <h2 class="page-title">运行详情</h2>
        <el-tag v-if="run" size="small" :type="runStatusTagType(run.status)">
          {{ runStatusLabel(run.status) }}
        </el-tag>
        <span v-if="run" class="hint mono">{{ shortId(run.run_id) }}</span>
      </div>
      <div class="head-actions">
        <el-button :loading="loading" @click="refreshAll()">刷新</el-button>
        <el-button
          v-if="canOperate && run && isRunCancellable(run.status)"
          type="danger"
          plain
          :loading="cancelling"
          @click="cancel"
        >
          取消运行
        </el-button>
      </div>
    </div>

    <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" />

    <el-card v-if="run" v-loading="loading" shadow="never" class="panel">
      <div class="panel-head">
        <span class="panel-title">任务信息</span>
        <span class="hint">{{ isRunActive(run.status) ? '进行中，页面每 5 秒自动刷新' : '已结束' }}</span>
      </div>
      <el-descriptions :column="3" border size="small">
        <el-descriptions-item label="运行 ID">
          <span class="mono">{{ run.run_id }}</span>
        </el-descriptions-item>
        <el-descriptions-item label="Trace">
          <span class="mono">{{ run.trace_id }}</span>
        </el-descriptions-item>
        <el-descriptions-item label="Agent">
          <span class="mono">{{ run.agent_id }}</span>
        </el-descriptions-item>
        <el-descriptions-item label="环境 / 种类">
          <el-tag size="small" effect="plain">{{ run.env }}</el-tag>
          <el-tag size="small" type="info" class="gap">
            {{ run.kind === 'PREVIEW' ? '预览' : '正式' }}
          </el-tag>
        </el-descriptions-item>
        <el-descriptions-item label="会话">
          <span class="mono">{{ run.session_id ?? '—' }}</span>
        </el-descriptions-item>
        <el-descriptions-item label="耗时">
          {{ formatDuration(run.started_at, run.finished_at) }}
        </el-descriptions-item>
        <el-descriptions-item label="版本">
          <span class="mono" :title="run.agent_version_id ?? ''">
            {{ run.agent_version_id ? shortId(run.agent_version_id) : '—' }}
          </span>
        </el-descriptions-item>
        <el-descriptions-item label="开始时间">{{ formatTime(run.started_at) }}</el-descriptions-item>
        <el-descriptions-item label="结束时间">{{ formatTime(run.finished_at) }}</el-descriptions-item>
        <el-descriptions-item label="应用 Skill" :span="3">
          <template v-if="appliedSkills.length">
            <el-tag
              v-for="item in appliedSkills"
              :key="item.label"
              size="small"
              type="info"
              class="gap"
            >
              {{ item.label }}
            </el-tag>
          </template>
          <span v-else class="hint">未应用 Skill</span>
        </el-descriptions-item>
      </el-descriptions>
    </el-card>

    <el-card v-if="run && isWaiting" shadow="never" class="panel waiting">
      <div class="panel-head">
        <span class="panel-title">等待人工输入</span>
        <span class="hint">决策会原样交给暂停点，由 Agent 逻辑决定如何处理</span>
      </div>
      <el-alert :title="waitingHint" type="warning" show-icon :closable="false" />
      <div v-if="interruptPayload" class="interrupt">
        <span class="block-title">暂停点请求内容</span>
        <JsonBlock :value="interruptPayload" max-height="220px" />
      </div>

      <el-radio-group v-model="decision" class="decision">
        <el-radio-button value="approve">通过</el-radio-button>
        <el-radio-button value="reject">拒绝</el-radio-button>
        <el-radio-button value="input">补充输入</el-radio-button>
      </el-radio-group>

      <el-input
        v-if="decision === 'reject'"
        v-model="decisionNote"
        type="textarea"
        :rows="2"
        maxlength="500"
        show-word-limit
        placeholder="拒绝原因（可选），会作为 note 一起提交"
        class="decision-input"
      />
      <el-input
        v-else-if="decision === 'input'"
        v-model="extraInput"
        type="textarea"
        :rows="4"
        placeholder='补充输入（JSON 对象），例如 {"answer": "同意", "amount": 100}'
        class="decision-input mono"
      />

      <div class="decision-actions">
        <el-button
          type="primary"
          :disabled="!canOperate"
          :loading="resuming"
          @click="submitResume"
        >
          提交决策
        </el-button>
        <span v-if="!canOperate" class="hint">当前账号没有 agent:invoke 权限，无法提交决策。</span>
      </div>
    </el-card>

    <el-card v-if="run && run.output !== null && run.output !== undefined" shadow="never" class="panel">
      <div class="panel-head">
        <span class="panel-title">输出</span>
      </div>
      <pre class="output">{{ outputText(run.output) }}</pre>
    </el-card>

    <el-card v-if="run && errorPayload" shadow="never" class="panel">
      <div class="panel-head">
        <span class="panel-title">失败原因</span>
      </div>
      <JsonBlock :value="errorPayload" max-height="220px" />
    </el-card>

    <el-card shadow="never" class="panel">
      <div class="panel-head">
        <span class="panel-title">执行链路</span>
        <span class="hint">按节点层级展示，展开节点可查看该节点下的模型与工具调用</span>
      </div>
      <RunTraceTree :trace="trace" :loading="traceLoading" :error="traceError" />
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

.title-group {
  display: flex;
  align-items: center;
  gap: 10px;
}

.page-head .page-title {
  margin: 0;
}

.head-actions {
  display: flex;
  gap: 8px;
}

.panel {
  border-radius: 10px;
  margin-bottom: 14px;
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

.gap {
  margin-left: 4px;
}

.waiting :deep(.el-alert) {
  margin-bottom: 10px;
}

.block-title {
  display: block;
  font-size: 12px;
  color: #6b7280;
  margin: 8px 0 4px;
}

.decision {
  margin-top: 12px;
}

.decision-input {
  margin-top: 10px;
}

.decision-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 12px;
}

.output {
  margin: 0;
  max-height: 320px;
  overflow: auto;
  padding: 10px 12px;
  border-radius: 8px;
  background: #f6f7fb;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  white-space: pre-wrap;
  word-break: break-word;
}
</style>
