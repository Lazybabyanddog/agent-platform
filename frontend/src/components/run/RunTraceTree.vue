<script setup lang="ts">
/** 执行链路拓扑：节点按 parent_span_id 分层，节点下挂模型/工具调用。 */
import { computed, ref, watch } from 'vue'

import type { RunTrace, TraceEntry, TraceNode } from '@/api/endpoints'
import JsonBlock from '@/components/JsonBlock.vue'
import { appliedSkillLabels } from '@/utils/appliedSkills'
import { formatTime, runStatusTagType } from '@/utils/runStatus'

const props = defineProps<{
  trace: RunTrace | null
  loading?: boolean
  error?: string | null
}>()

interface NodeRow {
  node: TraceNode
  depth: number
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** 按 parent_span_id 分层；父节点不存在的视为根，避免脏数据导致节点丢失。 */
const rows = computed<NodeRow[]>(() => {
  const nodes = props.trace?.nodes ?? []
  if (!nodes.length) return []
  const ids = new Set(nodes.map((node) => node.span_id))
  const children = new Map<string, TraceNode[]>()
  const roots: TraceNode[] = []
  for (const node of nodes) {
    const parent = node.parent_span_id && ids.has(node.parent_span_id) ? node.parent_span_id : null
    if (parent) {
      children.set(parent, [...(children.get(parent) ?? []), node])
    } else {
      roots.push(node)
    }
  }

  const ordered: NodeRow[] = []
  const visited = new Set<string>()
  const walk = (node: TraceNode, depth: number): void => {
    if (visited.has(node.span_id)) return
    visited.add(node.span_id)
    ordered.push({ node, depth })
    for (const child of children.get(node.span_id) ?? []) {
      walk(child, depth + 1)
    }
  }
  for (const root of roots) walk(root, 0)
  for (const node of nodes) walk(node, 0)
  return ordered
})

const expandedNodes = ref<string[]>([])
const expandedCalls = ref<string[]>([])

/** 换一次运行就清空展开状态，避免 span_id 复用造成误展开。 */
watch(
  () => props.trace?.run.run_id,
  () => {
    expandedNodes.value = []
    expandedCalls.value = []
  },
)

const allNodeIds = computed(() => rows.value.map((row) => row.node.span_id))
const allExpanded = computed(
  () => allNodeIds.value.length > 0 && allNodeIds.value.every((id) => expandedNodes.value.includes(id)),
)

function toggleAll(): void {
  expandedNodes.value = allExpanded.value ? [] : [...allNodeIds.value]
}

function isNodeExpanded(spanId: string): boolean {
  return expandedNodes.value.includes(spanId)
}

function toggleNode(spanId: string): void {
  expandedNodes.value = isNodeExpanded(spanId)
    ? expandedNodes.value.filter((item) => item !== spanId)
    : [...expandedNodes.value, spanId]
}

function isCallExpanded(spanId: string): boolean {
  return expandedCalls.value.includes(spanId)
}

function toggleCall(spanId: string): void {
  expandedCalls.value = isCallExpanded(spanId)
    ? expandedCalls.value.filter((item) => item !== spanId)
    : [...expandedCalls.value, spanId]
}

function callKind(entry: TraceEntry): 'model' | 'tool' | 'other' {
  if (entry.type === 'LLM_CALL') return 'model'
  if (entry.type === 'TOOL_CALL') return 'tool'
  return 'other'
}

function callKindLabel(entry: TraceEntry): string {
  const kind = callKind(entry)
  return kind === 'model' ? '模型调用' : kind === 'tool' ? '工具调用' : entry.type
}

function numberOrNull(value: unknown): number | null {
  return typeof value === 'number' ? value : null
}

/** 调用摘要只读结构，不推测业务语义。 */
function callMeta(entry: TraceEntry): string[] {
  const summary = isRecord(entry.summary) ? entry.summary : {}
  const parts: string[] = []
  const toolCount = numberOrNull(summary.tool_count)
  if (callKind(entry) === 'model') {
    if (toolCount !== null) parts.push(`工具卡 ${toolCount}`)
    if (entry.tokens) parts.push(`in ${entry.tokens.input} / out ${entry.tokens.output} tokens`)
  } else if (callKind(entry) === 'tool') {
    const keys = Array.isArray(summary.keys)
      ? summary.keys.filter((key): key is string => typeof key === 'string')
      : []
    if (keys.length) parts.push(`入参 ${keys.join('、')}`)
    const response = isRecord(summary.response) ? summary.response : null
    const chars = response ? numberOrNull(response.chars) : null
    if (chars !== null) parts.push(`响应 ${chars} 字符`)
  }
  return parts
}

function callContent(entry: TraceEntry): { request: unknown; response: unknown } | null {
  return entry.content ? { request: entry.content.request, response: entry.content.response } : null
}

const nodeCount = computed(() => props.trace?.nodes.length ?? 0)
const callCount = computed(() =>
  (props.trace?.nodes ?? []).reduce((total, node) => total + node.calls.length, 0),
)
const appliedSkills = computed(() => appliedSkillLabels(props.trace?.run.applied_skills))
</script>

<template>
  <div v-loading="loading" class="trace-tree">
    <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" />

    <template v-else-if="trace">
      <div class="trace-head">
        <el-tag size="small" :type="runStatusTagType(trace.run.status)">{{ trace.run.status }}</el-tag>
        <span class="hint mono">{{ trace.run.kind }} · {{ trace.run.env }}</span>
        <span class="hint">{{ nodeCount }} 个节点 · {{ callCount }} 次调用</span>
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
        <el-button v-if="nodeCount" link type="primary" size="small" @click="toggleAll">
          {{ allExpanded ? '全部收起' : '全部展开' }}
        </el-button>
      </div>

      <el-empty
        v-if="!nodeCount && !(trace.unattributed?.length ?? 0)"
        description="该次运行没有记录到执行链路（历史数据或未采集节点）"
        :image-size="56"
      />

      <div
        v-for="row in rows"
        :key="row.node.span_id"
        class="node"
        :class="{ 'node-slowest': row.node.is_slowest }"
        :style="{ marginLeft: `${row.depth * 18}px` }"
      >
        <div class="node-head" @click="toggleNode(row.node.span_id)">
          <span class="node-seq">{{ row.node.seq }}</span>
          <el-tag size="small" effect="dark" type="info">{{ row.node.node_name }}</el-tag>
          <el-tag v-if="row.node.retry_no > 0" size="small" type="warning" effect="plain">
            第 {{ row.node.retry_no + 1 }} 次进入
          </el-tag>
          <el-tag size="small" :type="runStatusTagType(row.node.status)">{{ row.node.status }}</el-tag>
          <el-tag v-if="row.node.is_slowest" size="small" type="warning">最慢节点</el-tag>
          <span class="node-latency">
            {{ row.node.latency_ms === null || row.node.latency_ms === undefined ? '未收尾' : `${row.node.latency_ms}ms` }}
          </span>
          <span class="hint">{{ formatTime(row.node.started_at) }}</span>
          <span class="hint">{{ row.node.calls.length }} 次调用</span>
          <el-button link type="primary" size="small" class="node-toggle">
            {{ isNodeExpanded(row.node.span_id) ? '收起' : '展开' }}
          </el-button>
        </div>

        <div v-show="isNodeExpanded(row.node.span_id)" class="node-body">
          <el-empty
            v-if="!row.node.calls.length"
            description="该节点下没有记录到模型或工具调用"
            :image-size="40"
          />

          <div v-for="entry in row.node.calls" :key="entry.span_id" class="call">
            <div class="call-head">
              <el-tag
                size="small"
                effect="plain"
                :type="callKind(entry) === 'model' ? 'primary' : callKind(entry) === 'tool' ? 'success' : 'info'"
              >
                {{ callKindLabel(entry) }}
              </el-tag>
              <span class="call-label">{{ entry.label || '—' }}</span>
              <el-tag size="small" :type="runStatusTagType(entry.status)">{{ entry.status }}</el-tag>
              <el-tag v-if="entry.is_slowest" size="small" type="warning">最慢调用</el-tag>
              <span class="call-latency">{{ entry.latency_ms }}ms</span>
              <span v-if="entry.error_code" class="error-code">{{ entry.error_code }}</span>
              <el-button link type="primary" size="small" @click="toggleCall(entry.span_id)">
                {{ isCallExpanded(entry.span_id) ? '收起详情' : '详情' }}
              </el-button>
            </div>

            <div v-if="callMeta(entry).length" class="call-meta">
              <span v-for="item in callMeta(entry)" :key="item">{{ item }}</span>
            </div>

            <div v-show="isCallExpanded(entry.span_id)" class="call-detail">
              <template v-if="callContent(entry)">
                <div class="detail-title">请求</div>
                <JsonBlock :value="callContent(entry)?.request" max-height="160px" />
                <div class="detail-title">响应</div>
                <JsonBlock :value="callContent(entry)?.response" max-height="160px" />
              </template>
              <el-alert
                v-else
                type="info"
                :closable="false"
                show-icon
                title="无正文查看权限，仅显示摘要。"
              />
              <div class="detail-title">摘要</div>
              <JsonBlock :value="entry.summary" max-height="140px" />
            </div>
          </div>

          <div class="node-io">
            <span class="detail-title">节点输入摘要</span>
            <JsonBlock :value="row.node.io_summary.input" max-height="140px" />
            <span class="detail-title">节点输出摘要</span>
            <JsonBlock :value="row.node.io_summary.output" max-height="140px" />
          </div>
        </div>
      </div>

      <div v-if="trace.unattributed?.length" class="unattributed">
        <div class="unattributed-title">
          未归属调用 {{ trace.unattributed.length }} 条（历史数据，节点 span 采集前产生）
        </div>
        <div v-for="entry in trace.unattributed" :key="entry.span_id" class="call">
          <div class="call-head">
            <el-tag
              size="small"
              effect="plain"
              :type="callKind(entry) === 'model' ? 'primary' : callKind(entry) === 'tool' ? 'success' : 'info'"
            >
              {{ callKindLabel(entry) }}
            </el-tag>
            <span class="call-label">{{ entry.label || '—' }}</span>
            <el-tag size="small" :type="runStatusTagType(entry.status)">{{ entry.status }}</el-tag>
            <span class="call-latency">{{ entry.latency_ms }}ms</span>
            <el-button link type="primary" size="small" @click="toggleCall(entry.span_id)">
              {{ isCallExpanded(entry.span_id) ? '收起详情' : '详情' }}
            </el-button>
          </div>
          <div v-show="isCallExpanded(entry.span_id)" class="call-detail">
            <JsonBlock :value="entry.summary" max-height="140px" />
          </div>
        </div>
      </div>
    </template>

    <el-empty v-else description="选择一次运行查看执行链路" :image-size="56" />
  </div>
</template>

<style scoped>
.trace-tree {
  min-height: 120px;
}

.trace-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}

.hint {
  font-size: 12px;
  color: #6b7280;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}

.node {
  border-left: 2px solid #e6e9f0;
  padding: 6px 0 6px 10px;
  margin-bottom: 4px;
}

.node-slowest {
  border-left-color: #f0b429;
}

.node-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  cursor: pointer;
}

.node-seq {
  display: grid;
  place-items: center;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: #eef2ff;
  color: #3b5bdb;
  font-size: 11px;
  font-weight: 600;
}

.node-slowest .node-seq {
  background: #fff4e5;
  color: #b45309;
}

.node-latency {
  font-size: 12px;
  color: #1f2430;
}

.node-slowest .node-latency {
  color: #b45309;
  font-weight: 600;
}

.node-toggle {
  margin-left: auto;
}

.node-body {
  margin: 8px 0 4px 28px;
}

.call {
  padding: 6px 0;
  border-bottom: 1px dashed #edf0f6;
}

.call:last-child {
  border-bottom: none;
}

.call-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.call-label {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  font-weight: 600;
  color: #1f2430;
  word-break: break-all;
}

.call-latency {
  font-size: 12px;
  color: #5a6478;
}

.error-code {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  color: #b91c1c;
}

.call-meta {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 4px;
  font-size: 12px;
  color: #5a6478;
}

.call-detail,
.node-io {
  margin-top: 6px;
}

.detail-title {
  display: block;
  margin: 8px 0 4px;
  font-size: 11px;
  color: #6b7280;
}

.unattributed {
  margin-top: 14px;
  padding-top: 10px;
  border-top: 1px dashed #e5e7eb;
}

.unattributed-title {
  font-size: 12px;
  color: #6b7280;
  margin-bottom: 6px;
}
</style>
