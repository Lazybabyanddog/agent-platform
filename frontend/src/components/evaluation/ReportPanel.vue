<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'

import {
  compareEvaluationReports,
  getEvaluationReport,
  listEvaluationRuns,
  type EvalReport,
  type ReportCompareResult,
  type ReportFailureItem,
} from '@/api/endpoints'
import { useSessionStore } from '@/stores/session'

import { formatPercent, formatTime, formatEvalError } from './utils'

const route = useRoute()
const router = useRouter()
const session = useSessionStore()

const canRead = computed(() => session.can('evaluation:read'))

const runs = ref<Awaited<ReturnType<typeof listEvaluationRuns>>>([])
const loadingRuns = ref(false)
const selectedReportRunId = ref<string>('')
const report = ref<EvalReport | null>(null)
const reportLoading = ref(false)

const compareRunIds = ref<string[]>([])
const compareLoading = ref(false)
const compareResult = ref<ReportCompareResult | null>(null)
const compareModeLabel = ref('')

function selectReportRun(runId: string): void {
  if (!canRead.value || !runId) return
  selectedReportRunId.value = runId
  const query = { ...route.query, tab: 'reports', run_id: runId }
  void router.replace({ query })
  void loadReport(runId)
}

async function loadReport(runId: string): Promise<void> {
  if (!canRead.value || !runId) return
  reportLoading.value = true
  try {
    report.value = await getEvaluationReport(runId)
  } catch (error) {
    ElMessage.error(formatEvalError(error))
  } finally {
    reportLoading.value = false
  }
}

async function loadRuns(): Promise<void> {
  if (!canRead.value) return
  loadingRuns.value = true
  try {
    runs.value = await listEvaluationRuns({ limit: 200 })
  } catch (error) {
    ElMessage.error(formatEvalError(error))
  } finally {
    loadingRuns.value = false
  }
}

async function runCompare(runIds: string[], label: string, candidateKeys?: string[]): Promise<void> {
  if (!canRead.value) return
  if (runIds.length < 1) {
    ElMessage.warning('请至少选择一个运行批次进行对比')
    return
  }
  compareLoading.value = true
  try {
    compareResult.value = await compareEvaluationReports({
      run_ids: runIds,
      candidate_keys: candidateKeys,
    })
    compareModeLabel.value = label
  } catch (error) {
    ElMessage.error(formatEvalError(error))
  } finally {
    compareLoading.value = false
  }
}

function compareSelectedRuns(): void {
  void runCompare(compareRunIds.value, `跨运行对比（${compareRunIds.value.length} 个批次）`)
}

function compareCurrentCandidates(): void {
  const runId = report.value?.run_id ?? selectedReportRunId.value
  if (!runId) return
  void runCompare([runId], `单运行候选对比（${runId.slice(0, 8)}…）`)
}

function mismatchText(item: Record<string, unknown>): string {
  const field = String(item.field ?? '字段')
  const expected = String(item.expected ?? '')
  const actualByRun = item.actual_by_run
  if (actualByRun && typeof actualByRun === 'object') {
    const pairs = Object.entries(actualByRun as Record<string, unknown>).map(
      ([runId, val]) => `${runId.slice(0, 8)}…: ${String(val)}`,
    )
    return `${field} 版本不一致（基准 ${expected}）→ ${pairs.join('；')}`
  }
  return `${field}: ${JSON.stringify(item)}`
}

type CompareUniqueFailure = NonNullable<ReportCompareResult['unique_failures']>[number]

function uniqueFailureText(item: CompareUniqueFailure): string {
  return `${item.case_key}：仅分组「${item.group_key}」存在未通过判定`
}

watch(
  () => route.query.run_id,
  (val) => {
    if (!canRead.value || typeof val !== 'string' || !val) return
    if (val !== selectedReportRunId.value) {
      selectedReportRunId.value = val
      void loadReport(val)
    }
  },
)

onMounted(async () => {
  // 无 evaluation:read 时整页不请求任何评估数据
  if (!canRead.value) return
  await loadRuns()
  const initial = typeof route.query.run_id === 'string' ? route.query.run_id : ''
  if (initial) {
    selectedReportRunId.value = initial
    await loadReport(initial)
  } else if (runs.value.length) {
    const terminal = runs.value.find((r) => r.status === 'SUCCESS')
    const target = terminal ?? runs.value[0]
    selectedReportRunId.value = target.id
    await loadReport(target.id)
  }
})

function isFailedLike(item: ReportFailureItem): string {
  if (item.verdict_status === 'VALID' && item.passed === false) return '未通过（规则判定）'
  if (item.verdict_status === 'TRACE_MISSING') return '轨迹缺失'
  if (item.failure_category === 'RATE_LIMIT') return '限流失败'
  if (item.failure_category === 'BUDGET_EXCEEDED') return '预算未执行'
  if (item.failure_category === 'CANCELLED') return '已取消'
  if (item.failure_category === 'SCORING_ERROR') return '评分错误'
  return item.failure_category ?? item.status
}

function fmtCost(c: EvalReport['cost']): string {
  return `${c.total_tokens} tok / ${c.llm_call_count} 次调用`
}
</script>

<template>
  <div class="report-panel">
    <el-result
      v-if="!canRead"
      icon="warning"
      title="无权访问评估报告"
      sub-title="当前账号缺少 evaluation:read 权限，页面未发起任何报告数据请求。"
    />

    <template v-else>
      <el-card shadow="never" class="mb12">
        <div class="toolbar-row">
          <div class="toolbar-item">
            <span class="label">查看单批报告：</span>
            <el-select
              :model-value="selectedReportRunId"
              filterable
              placeholder="选择运行批次"
              style="width: 360px"
              @update:model-value="(val: string) => selectReportRun(val)"
            >
              <el-option
                v-for="r in runs"
                :key="r.id"
                :label="`${r.id.slice(0, 8)}… [${r.status}]${r.source_run_id ? '（复跑）' : ''} ${formatTime(r.created_at)}`"
                :value="r.id"
              />
            </el-select>
            <el-button size="small" class="ml8" @click="loadRuns">刷新列表</el-button>
            <el-button
              v-if="report"
              size="small"
              type="primary"
              plain
              class="ml8"
              @click="compareCurrentCandidates"
            >
              对比本批候选
            </el-button>
          </div>
          <div class="toolbar-item">
            <span class="label">跨运行多选对比：</span>
            <el-select
              v-model="compareRunIds"
              multiple
              filterable
              collapse-tags
              placeholder="选择 2 个及以上运行"
              style="width: 360px"
            >
              <el-option
                v-for="r in runs"
                :key="r.id"
                :label="`${r.id.slice(0, 8)}… [${r.status}]`"
                :value="r.id"
              />
            </el-select>
            <el-button
              type="primary"
              size="small"
              class="ml8"
              :loading="compareLoading"
              @click="compareSelectedRuns"
            >
              对比所选运行
            </el-button>
          </div>
        </div>
      </el-card>

      <el-card
        v-if="compareResult"
        v-loading="compareLoading"
        shadow="never"
        class="mb12"
      >
        <template #header>
          <div class="toolbar-row">
            <strong>{{ compareModeLabel }} 结果</strong>
            <el-button link size="small" @click="compareResult = null">关闭对比</el-button>
          </div>
        </template>

        <!-- 不兼容时只渲染版本不一致原因清单，绝不渲染任何通过率、得分或差异数字 -->
        <template v-if="!compareResult.compatible">
          <el-alert
            type="warning"
            :closable="false"
            title="所选运行版本绑定不一致，不能进行同口径对比（仅展示不一致原因）"
            class="mb8"
          />
          <ul class="mismatch-list">
            <li v-for="(m, idx) in compareResult.mismatches ?? []" :key="idx">
              {{ mismatchText(m) }}
            </li>
          </ul>
        </template>

        <template v-else>
          <el-table :data="compareResult.groups ?? []" size="small" border class="mb8">
            <el-table-column label="分组" min-width="160">
              <template #default="{ row }">
                <div>{{ row.label }}</div>
                <div class="sub-text">{{ row.group_key.slice(0, 12) }}</div>
              </template>
            </el-table-column>
            <el-table-column label="验收集通过率（valid 分母）" width="190">
              <template #default="{ row }">
                {{ formatPercent(row.validation.pass_rate) }}（{{ row.validation.passed }}/{{
                  row.validation.valid_count
                }}）
              </template>
            </el-table-column>
            <el-table-column label="验收集均分" width="100">
              <template #default="{ row }">{{ row.validation.avg_score ?? '—' }}</template>
            </el-table-column>
            <el-table-column label="调参集通过率" width="130">
              <template #default="{ row }">{{ formatPercent(row.tuning.pass_rate) }}</template>
            </el-table-column>
            <el-table-column label="Token / 调用" min-width="160">
              <template #default="{ row }">{{ fmtCost(row.cost) }}</template>
            </el-table-column>
            <el-table-column label="平均耗时" width="110">
              <template #default="{ row }">
                {{ row.cost.avg_latency_ms !== null ? `${row.cost.avg_latency_ms} ms` : '—' }}
              </template>
            </el-table-column>
          </el-table>

          <div class="sub-title">
            仅在单组未通过的用例清单（{{ (compareResult.unique_failures ?? []).length }}）
          </div>
          <ul v-if="(compareResult.unique_failures ?? []).length" class="mismatch-list">
            <li v-for="(u, idx) in compareResult.unique_failures ?? []" :key="idx">
              {{ uniqueFailureText(u) }}
            </li>
          </ul>
          <div v-else class="hint-text">没有仅在单一分组未通过的用例</div>
        </template>
      </el-card>

      <div v-loading="reportLoading">
        <template v-if="report">
          <el-card shadow="never" class="mb12">
            <template #header>
              <div class="toolbar-row">
                <div>
                  <strong>评估报告 {{ report.run_id.slice(0, 8) }}…</strong>
                  <el-tag size="small" class="ml8" :type="report.ready ? 'success' : 'warning'">
                    {{ report.ready ? '终态结论' : '非终态实时快照（非最终结论）' }}
                  </el-tag>
                  <el-tag v-if="report.source_run_id" type="warning" size="small" class="ml8">
                    复跑报告（复用来源绑定）
                  </el-tag>
                </div>
                <div>
                  <el-button
                    v-if="report.source_run_id"
                    link
                    type="primary"
                    size="small"
                    @click="selectReportRun(report.source_run_id)"
                  >
                    查看来源运行 {{ report.source_run_id.slice(0, 8) }}…
                  </el-button>
                  <span class="sub-text ml8">revision={{ report.revision }} | scorer={{ report.scorer_type }}</span>
                </div>
              </div>
            </template>

            <el-alert
              v-if="!report.ready"
              type="info"
              :closable="false"
              class="mb8"
              :title="`当前批次尚未终态（状态 ${report.status}），报告为非终态快照 ready=false；进度 ${report.progress.processed}/${report.progress.total}`"
            />
            <div v-if="report.source_run_id" class="hint-text mb8">
              复跑来源运行：{{ report.source_run_id }}（沿用原数据集版本与评分器版本）
            </div>

            <el-descriptions :column="3" size="small" border class="mb12">
              <el-descriptions-item label="数据集版本 ID">
                {{ report.dataset_version_id }}
              </el-descriptions-item>
              <el-descriptions-item label="评分器版本 ID" :span="2">
                {{ report.scorer_version_id }}
              </el-descriptions-item>
            </el-descriptions>

            <el-row :gutter="12" class="mb12">
              <el-col :span="8">
                <el-card shadow="never" class="metric-card validation-card">
                  <div class="card-title">验收集结论（VALIDATION）</div>
                  <div class="big-number">{{ formatPercent(report.validation.pass_rate) }}</div>
                  <div class="card-desc">
                    通过 {{ report.validation.passed }} / 有效 {{ report.validation.valid_count }}（总单元
                    {{ report.validation.total_units }}）
                  </div>
                  <div class="card-desc">有效均分：{{ report.validation.avg_score ?? '—' }}</div>
                </el-card>
              </el-col>
              <el-col :span="8">
                <el-card shadow="never" class="metric-card">
                  <div class="card-title">调参集独立统计（TUNING，不计入验收结论）</div>
                  <div class="big-number tuning">{{ formatPercent(report.tuning.pass_rate) }}</div>
                  <div class="card-desc">
                    通过 {{ report.tuning.passed }} / 有效 {{ report.tuning.valid_count }}（总单元
                    {{ report.tuning.total_units }}）
                  </div>
                  <div class="card-desc">有效均分：{{ report.tuning.avg_score ?? '—' }}</div>
                </el-card>
              </el-col>
              <el-col :span="8">
                <el-card shadow="never" class="metric-card">
                  <div class="card-title">失败与未通过分类计数（整体 / 验收集）</div>
                  <div class="fail-grid">
                    <span>未通过判定：{{ report.overall.failed_verdict }} / {{ report.validation.failed_verdict }}</span>
                    <span>限流失败：{{ report.overall.rate_limited }} / {{ report.validation.rate_limited }}</span>
                    <span>执行失败：{{ report.overall.execution_error }} / {{ report.validation.execution_error }}</span>
                    <span>评分错误：{{ report.overall.scoring_error }} / {{ report.validation.scoring_error }}</span>
                    <span>轨迹缺失：{{ report.overall.trace_missing }} / {{ report.validation.trace_missing }}</span>
                    <span>预算未执行：{{ report.overall.budget_exceeded }} / {{ report.validation.budget_exceeded }}</span>
                    <span>已取消：{{ report.overall.cancelled }} / {{ report.validation.cancelled }}</span>
                    <span>进行中：{{ report.overall.in_progress }} / {{ report.validation.in_progress }}</span>
                  </div>
                </el-card>
              </el-col>
            </el-row>

            <div class="sub-title">按候选分组</div>
            <el-table :data="report.by_candidate" size="small" border class="mb12">
              <el-table-column prop="candidate_key" label="候选" width="100" />
              <el-table-column prop="label" label="名称" width="120" />
              <el-table-column label="模型 / config_hash" min-width="180">
                <template #default="{ row }">
                  <div class="sub-text">{{ row.model_id || '—' }}</div>
                  <div class="sub-text">hash: {{ row.config_hash.slice(0, 12) }}</div>
                </template>
              </el-table-column>
              <el-table-column label="验收集通过率" width="170">
                <template #default="{ row }">
                  {{ formatPercent(row.validation.pass_rate) }}（{{ row.validation.passed }}/{{
                    row.validation.valid_count
                  }}）
                </template>
              </el-table-column>
              <el-table-column label="调参集通过率" width="120">
                <template #default="{ row }">{{ formatPercent(row.tuning.pass_rate) }}</template>
              </el-table-column>
              <el-table-column label="成本汇总" min-width="150">
                <template #default="{ row }">{{ fmtCost(row.cost) }}</template>
              </el-table-column>
            </el-table>

            <div class="sub-title">按标签分组</div>
            <div class="hint-text mb8">{{ report.tag_note }}</div>
            <el-table :data="report.by_tag" size="small" border class="mb12">
              <el-table-column prop="tag" label="标签" width="140" />
              <el-table-column label="验收集通过率（有效项数）" min-width="190">
                <template #default="{ row }">
                  {{ formatPercent(row.validation.pass_rate) }}（{{ row.validation.passed }}/{{
                    row.validation.valid_count
                  }}，共 {{ row.validation.total_units }} 单元）
                </template>
              </el-table-column>
              <el-table-column label="调参集通过率" min-width="140">
                <template #default="{ row }">
                  {{ formatPercent(row.tuning.pass_rate) }}（有效 {{ row.tuning.valid_count }}）
                </template>
              </el-table-column>
              <el-table-column label="全部单元（含跨标签重叠）" min-width="180">
                <template #default="{ row }">{{ row.overall.total_units }} 单元</template>
              </el-table-column>
            </el-table>

            <div class="sub-title">成本与耗时分布</div>
            <el-table
              :data="[
                { label: '全部候选汇总', cost: report.cost },
                ...report.by_candidate.map((c) => ({ label: `${c.candidate_key}（${c.label}）`, cost: c.cost })),
              ]"
              size="small"
              border
              class="mb12"
            >
              <el-table-column prop="label" label="范围" min-width="160" />
              <el-table-column label="执行 Run 数" width="100">
                <template #default="{ row }">{{ row.cost.execution_run_count }}</template>
              </el-table-column>
              <el-table-column label="LLM 调用" width="90">
                <template #default="{ row }">{{ row.cost.llm_call_count }}</template>
              </el-table-column>
              <el-table-column label="Input / Output Token" width="180">
                <template #default="{ row }">
                  {{ row.cost.input_tokens }} / {{ row.cost.output_tokens }}
                </template>
              </el-table-column>
              <el-table-column label="总 Token" width="100">
                <template #default="{ row }">{{ row.cost.total_tokens }}</template>
              </el-table-column>
              <el-table-column label="限流拒绝次数" width="105">
                <template #default="{ row }">{{ row.cost.rate_limited_calls }}</template>
              </el-table-column>
              <el-table-column label="Avg / P50 / P95 延迟" min-width="180">
                <template #default="{ row }">
                  {{ row.cost.avg_latency_ms ?? '—' }} / {{ row.cost.p50_latency_ms ?? '—' }} /
                  {{ row.cost.p95_latency_ms ?? '—' }} ms
                </template>
              </el-table-column>
            </el-table>

            <div class="sub-title">失败与未通过样例下钻（{{ report.failures.length }}）</div>
            <el-table :data="report.failures" size="small" border max-height="460">
              <el-table-column type="expand">
                <template #default="{ row }">
                  <div class="failure-detail">
                    <p><strong>原因说明：</strong>{{ row.reason || '—' }}</p>
                    <p>
                      <strong>期望行为：</strong>{{ row.expected_behavior || '—' }} &nbsp;|&nbsp;
                      <strong>输出配置：</strong>{{ row.output_source ? JSON.stringify(row.output_source) : '—' }}
                    </p>
                    <p><strong>被评正文：</strong></p>
                    <pre class="pre-box">{{ row.actual_output ?? '（无正文）' }}</pre>
                    <p><strong>评分依据 evidence：</strong></p>
                    <pre class="pre-box">{{ JSON.stringify(row.evidence, null, 2) }}</pre>
                    <p class="sub-text">
                      执行 Run：{{ row.execution_run_id || '—' }} ｜ trace_id：{{ row.trace_id || '—' }} ｜ 输入：{{
                        JSON.stringify(row.input_values)
                      }}
                    </p>
                  </div>
                </template>
              </el-table-column>
              <el-table-column prop="candidate_key" label="候选" width="100" />
              <el-table-column prop="case_key" label="用例" min-width="120" />
              <el-table-column label="分区" width="110">
                <template #default="{ row }">{{ row.partitions.join(', ') }}</template>
              </el-table-column>
              <el-table-column label="类别" width="140">
                <template #default="{ row }">{{ isFailedLike(row) }}</template>
              </el-table-column>
              <el-table-column prop="score" label="分数" width="80" />
              <el-table-column label="原因摘要" min-width="200" show-overflow-tooltip>
                <template #default="{ row }">{{ row.reason || '—' }}</template>
              </el-table-column>
            </el-table>
          </el-card>
        </template>
        <el-empty v-else description="请选择一个运行批次查看报告" />
      </div>
    </template>
  </div>
</template>

<style scoped>
.mb12 {
  margin-bottom: 12px;
}
.mb8 {
  margin-bottom: 8px;
}
.ml8 {
  margin-left: 8px;
}
.toolbar-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.toolbar-item {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
}
.label {
  font-size: 13px;
  margin-right: 8px;
}
.metric-card {
  background: #fafbfc;
}
.card-title {
  font-size: 13px;
  font-weight: 600;
  color: #374151;
}
.big-number {
  font-size: 30px;
  font-weight: 700;
  color: #2563eb;
  margin: 8px 0;
}
.big-number.tuning {
  color: #6b7280;
}
.card-desc {
  font-size: 12px;
  color: #4b5563;
  line-height: 1.7;
}
.fail-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 4px 10px;
  font-size: 12px;
  margin-top: 8px;
  color: #4b5563;
}
.sub-title {
  font-weight: 600;
  font-size: 13px;
  margin: 10px 0 6px;
}
.sub-text {
  font-size: 12px;
  color: #6b7280;
}
.hint-text {
  font-size: 12px;
  color: #6b7280;
}
.mismatch-list {
  margin: 6px 0 0;
  padding-left: 20px;
  line-height: 1.8;
  font-size: 13px;
}
.pre-box {
  background: #f8fafc;
  border: 1px solid #e5e7eb;
  border-radius: 4px;
  padding: 8px;
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 180px;
  overflow: auto;
  font-size: 12px;
}
.failure-detail {
  font-size: 12px;
  padding: 4px 8px;
}
</style>
