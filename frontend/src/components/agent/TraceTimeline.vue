<script setup lang="ts">
import { computed, ref } from 'vue'

import type { RunTrace, TraceEntry } from '@/api/endpoints'
import JsonBlock from '@/components/JsonBlock.vue'
import { appliedSkillLabels } from '@/utils/appliedSkills'

const props = defineProps<{
  trace: RunTrace | null
  loading?: boolean
  error?: string | null
}>()

interface ToolCard {
  name: string
  description: string | null
  parameters: unknown
}

interface StepView {
  spanId: string
  kind: 'model' | 'tool' | 'other'
  typeLabel: string
  label: string
  status: string
  latencyMs: number
  startedAt: string
  isSlowest: boolean
  errorCode: string | null
  /** 模型本次携带的工具卡数量；null 表示未采集。 */
  toolCount: number | null
  inputTokens: number | null
  outputTokens: number | null
  messageCount: number | null
  /** 工具入参的字段名（服务端只记摘要，不记值）。 */
  paramKeys: string[]
  argChars: number | null
  responseChars: number | null
  responseOk: boolean | null
  remoteToolName: string | null
  cards: ToolCard[]
  content: { request: unknown; response: unknown } | null
  summary: Record<string, unknown>
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function numberOrNull(value: unknown): number | null {
  return typeof value === 'number' ? value : null
}

function boolOrNull(value: unknown): boolean | null {
  return typeof value === 'boolean' ? value : null
}

function stringOrNull(value: unknown): string | null {
  return typeof value === 'string' && value !== '' ? value : null
}

function toolCards(entry: TraceEntry): ToolCard[] {
  const request = entry.content?.request
  if (!isRecord(request)) return []
  const tools = request.tools
  if (!Array.isArray(tools)) return []
  const cards: ToolCard[] = []
  for (const item of tools) {
    if (!isRecord(item)) continue
    cards.push({
      name: stringOrNull(item.name) ?? '未命名工具',
      description: stringOrNull(item.description),
      parameters: item.parameters ?? null,
    })
  }
  return cards
}

function toStep(entry: TraceEntry): StepView {
  const summary = isRecord(entry.summary) ? entry.summary : {}
  const response = isRecord(summary.response) ? summary.response : null
  const rawKeys = summary.keys
  const paramKeys = Array.isArray(rawKeys)
    ? rawKeys.filter((key): key is string => typeof key === 'string')
    : []

  const kind = entry.type === 'LLM_CALL' ? 'model' : entry.type === 'TOOL_CALL' ? 'tool' : 'other'
  return {
    spanId: entry.span_id,
    kind,
    typeLabel: kind === 'model' ? '模型调用' : kind === 'tool' ? '工具调用' : entry.type,
    label: entry.label,
    status: entry.status,
    latencyMs: entry.latency_ms,
    startedAt: entry.started_at,
    isSlowest: entry.is_slowest === true,
    errorCode: entry.error_code ?? null,
    toolCount: numberOrNull(summary.tool_count),
    inputTokens: entry.tokens ? entry.tokens.input : null,
    outputTokens: entry.tokens ? entry.tokens.output : null,
    messageCount: numberOrNull(summary.message_count),
    paramKeys,
    argChars: numberOrNull(summary.chars),
    responseChars: response ? numberOrNull(response.chars) : null,
    responseOk: response ? boolOrNull(response.ok) : null,
    remoteToolName: response ? stringOrNull(response.remote_tool_name) : null,
    cards: toolCards(entry),
    content: entry.content
      ? { request: entry.content.request, response: entry.content.response }
      : null,
    summary,
  }
}

/** 按开始时间合并模型与工具调用；时间相同则保持服务端顺序。 */
const steps = computed<StepView[]>(() => {
  const entries = props.trace?.entries ?? []
  return entries
    .map((entry, index) => ({ entry, index, at: Date.parse(entry.started_at) }))
    .sort((left, right) => {
      if (Number.isFinite(left.at) && Number.isFinite(right.at) && left.at !== right.at) {
        return left.at - right.at
      }
      return left.index - right.index
    })
    .map((item) => toStep(item.entry))
})

const expanded = ref<string[]>([])

const appliedSkills = computed(() => appliedSkillLabels(props.trace?.run.applied_skills))

function isExpanded(spanId: string): boolean {
  return expanded.value.includes(spanId)
}

function toggle(spanId: string): void {
  expanded.value = isExpanded(spanId)
    ? expanded.value.filter((item) => item !== spanId)
    : [...expanded.value, spanId]
}

function statusType(status: string): 'success' | 'danger' | 'info' {
  if (status === 'SUCCESS') return 'success'
  if (status === 'FAILED') return 'danger'
  return 'info'
}

function formatTime(value: string): string {
  const at = new Date(value)
  return Number.isNaN(at.getTime())
    ? value
    : at.toLocaleTimeString('zh-CN', { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit' })
}
</script>

<template>
  <div v-loading="loading" class="trace-timeline">
    <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" />

    <template v-else-if="trace">
      <div class="trace-head">
        <el-tag size="small" :type="statusType(trace.run.status)">{{ trace.run.status }}</el-tag>
        <span class="hint">
          {{ trace.run.kind }} · {{ trace.run.env }} · {{ steps.length }} 个步骤
        </span>
        <el-tag
          v-if="trace.slowest_latency_ms !== null && trace.slowest_latency_ms !== undefined"
          size="small"
          type="warning"
          effect="plain"
        >
          最慢 {{ trace.slowest_latency_ms }}ms
        </el-tag>
        <template v-if="appliedSkills.length">
          <el-tag
            v-for="item in appliedSkills"
            :key="item.label"
            size="small"
            type="info"
            effect="plain"
          >
            Skill {{ item.label }}
          </el-tag>
        </template>
        <span class="hint mono">{{ trace.run.run_id.slice(0, 8) }}…</span>
      </div>

      <el-empty
        v-if="!steps.length"
        description="该次运行没有记录到执行步骤"
        :image-size="56"
      />

      <div
        v-for="(step, index) in steps"
        :key="step.spanId"
        class="step"
        :class="{ 'step-slowest': step.isSlowest }"
      >
        <div class="step-rail">
          <span class="step-index">{{ index + 1 }}</span>
        </div>

        <div class="step-body">
          <div class="step-head">
            <el-tag
              size="small"
              effect="plain"
              :type="step.kind === 'model' ? 'primary' : step.kind === 'tool' ? 'success' : 'info'"
            >
              {{ step.typeLabel }}
            </el-tag>
            <span class="step-label">{{ step.label || '—' }}</span>
            <el-tag v-if="step.isSlowest" size="small" type="warning">最慢</el-tag>
            <el-tag size="small" :type="statusType(step.status)">{{ step.status }}</el-tag>
            <span class="step-latency">{{ step.latencyMs }}ms</span>
            <span class="hint">{{ formatTime(step.startedAt) }}</span>
          </div>

          <div class="step-meta">
            <template v-if="step.kind === 'model'">
              <span v-if="step.toolCount !== null" class="meta-strong">
                携带 {{ step.toolCount }} 个工具卡
              </span>
              <span v-else class="hint">工具卡数量未采集</span>
              <span v-if="step.messageCount !== null">消息 {{ step.messageCount }} 条</span>
              <span v-if="step.inputTokens !== null || step.outputTokens !== null">
                in {{ step.inputTokens ?? 0 }} / out {{ step.outputTokens ?? 0 }} tokens
              </span>
            </template>

            <template v-else-if="step.kind === 'tool'">
              <span v-if="step.paramKeys.length" class="meta-strong">
                入参 {{ step.paramKeys.join('、') }}
              </span>
              <span v-else-if="step.argChars !== null" class="hint">
                入参 {{ step.argChars }} 字符
              </span>
              <span v-else class="hint">入参未采集</span>
              <span v-if="step.responseChars !== null">
                响应 {{ step.responseChars }} 字符
                <el-tag
                  v-if="step.responseOk !== null"
                  size="small"
                  :type="step.responseOk ? 'success' : 'danger'"
                  effect="plain"
                >
                  {{ step.responseOk ? 'ok' : '失败' }}
                </el-tag>
              </span>
              <span v-if="step.remoteToolName" class="hint">远端 {{ step.remoteToolName }}</span>
              <span v-if="step.errorCode" class="error-code">{{ step.errorCode }}</span>
            </template>

            <template v-else>
              <span class="hint">{{ step.status }}</span>
            </template>
          </div>

          <div v-if="step.kind === 'model' && step.cards.length" class="tool-cards">
            <div class="cards-title">本次携带的工具卡</div>
            <div v-for="card in step.cards" :key="card.name" class="tool-card">
              <span class="card-name">{{ card.name }}</span>
              <span v-if="card.description" class="card-desc">{{ card.description }}</span>
            </div>
          </div>
          <div v-else-if="step.kind === 'model' && step.toolCount" class="hint cards-missing">
            携带 {{ step.toolCount }} 个工具卡；原始请求未包含工具定义，可展开查看。
          </div>

          <el-button link size="small" type="primary" class="detail-toggle" @click="toggle(step.spanId)">
            {{ isExpanded(step.spanId) ? '收起详情' : '展开详情' }}
          </el-button>

          <div v-show="isExpanded(step.spanId)" class="step-detail">
            <template v-if="step.content">
              <div class="config-sub">请求</div>
              <JsonBlock :value="step.content.request" max-height="180px" />
              <div class="config-sub">响应</div>
              <JsonBlock :value="step.content.response" max-height="180px" />
            </template>
            <el-alert
              v-else
              type="info"
              :closable="false"
              show-icon
              title="无正文查看权限，仅显示摘要与长度。"
            />
            <div class="config-sub">摘要</div>
            <JsonBlock :value="step.summary" max-height="140px" />
          </div>
        </div>
      </div>
    </template>

    <el-empty v-else description="发起一次调用，或从下方选择一次运行" :image-size="56" />
  </div>
</template>

<style scoped>
.trace-timeline {
  min-height: 120px;
}

.trace-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}

.hint {
  font-size: 12px;
  color: #6b7280;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}

.step {
  display: flex;
  gap: 10px;
}

.step-rail {
  position: relative;
  width: 22px;
  flex: none;
  display: flex;
  justify-content: center;
}

.step-rail::after {
  content: '';
  position: absolute;
  top: 24px;
  bottom: 0;
  width: 1px;
  background: #e6e9f0;
}

.step:last-child .step-rail::after {
  display: none;
}

.step-index {
  display: grid;
  place-items: center;
  width: 22px;
  height: 22px;
  border-radius: 50%;
  background: #eef2ff;
  color: #3b5bdb;
  font-size: 11px;
  font-weight: 600;
}

.step-slowest .step-index {
  background: #fff4e5;
  color: #b45309;
}

.step-body {
  flex: 1;
  min-width: 0;
  padding-bottom: 14px;
}

.step-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.step-label {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 13px;
  font-weight: 600;
  color: #1f2430;
  word-break: break-all;
}

.step-latency {
  font-size: 12px;
  color: #1f2430;
}

.step-slowest .step-latency {
  color: #b45309;
  font-weight: 600;
}

.step-meta {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 6px;
  font-size: 12px;
  color: #5a6478;
}

.meta-strong {
  color: #1f2430;
}

.error-code {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  color: #b91c1c;
}

.tool-cards {
  margin-top: 8px;
  padding: 8px 10px;
  border-radius: 8px;
  background: #f7f9fc;
}

.cards-title {
  font-size: 11px;
  color: #6b7280;
  margin-bottom: 4px;
}

.tool-card {
  display: flex;
  gap: 8px;
  font-size: 12px;
  padding: 2px 0;
}

.card-name {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  color: #1f2430;
  flex: none;
}

.card-desc {
  color: #5a6478;
}

.cards-missing {
  margin-top: 6px;
}

.detail-toggle {
  margin-top: 4px;
}

.step-detail {
  margin-top: 6px;
}

.config-sub {
  margin: 8px 0 4px;
  font-size: 11px;
  color: #6b7280;
}
</style>
