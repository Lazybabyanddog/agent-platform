import { ApiError, describeError } from '@/api/client'

/** 把后端返回的 details 中除 field/reason 外的定位字段一并展开，便于展示差异与冲突明细。 */
export function errorDetailLines(error: unknown): string[] {
  if (!(error instanceof ApiError) || !error.details.length) {
    return error instanceof Error ? [error.message] : [String(error)]
  }
  return error.details.map((item) => {
    const extra = item as unknown as Record<string, unknown>
    const parts: string[] = []
    if (item.field) parts.push(String(item.field))
    for (const key of ['case_id', 'case_key', 'candidate_key', 'variable', 'index']) {
      if (extra[key] !== undefined && extra[key] !== null) {
        parts.push(`${key}=${String(extra[key])}`)
      }
    }
    if (Array.isArray(extra.diff_dimensions) && extra.diff_dimensions.length) {
      parts.push(`差异维度: ${extra.diff_dimensions.join(', ')}`)
    }
    if (item.reason) parts.push(String(item.reason))
    if (!parts.length) return JSON.stringify(extra)
    return parts.join(' | ')
  })
}

export function formatEvalError(error: unknown): string {
  const lines = errorDetailLines(error)
  const base = describeError(error)
  const extra = lines.filter((line) => !base.includes(line))
  return extra.length ? `${base}\n${extra.join('\n')}` : base
}

export const EVAL_RUN_STATUS_LABELS: Record<string, string> = {
  PENDING: '待执行',
  RUNNING: '运行中',
  SUCCESS: '成功',
  FAILED: '失败',
  CANCELLED: '已取消',
}

export function evalRunTagType(status: string): 'success' | 'warning' | 'danger' | 'info' | 'primary' {
  if (status === 'SUCCESS') return 'success'
  if (status === 'FAILED') return 'danger'
  if (status === 'CANCELLED') return 'info'
  if (status === 'RUNNING') return 'primary'
  return 'warning'
}

export const UNIT_STATUS_LABELS: Record<string, string> = {
  PENDING: '待执行',
  EXECUTING: '执行中',
  SCORING: '评分中',
  COMPLETED: '已完成',
  FAILED: '失败',
  CANCELLED: '已取消',
  SKIPPED_BUDGET: '预算跳过',
}

export const FAILURE_CATEGORY_LABELS: Record<string, string> = {
  RATE_LIMIT: '限流失败',
  EXECUTION_ERROR: '执行失败',
  SCORING_ERROR: '评分错误',
  TRACE_MISSING: '轨迹缺失',
  BUDGET_EXCEEDED: '预算未执行',
  CANCELLED: '已取消',
}

export function formatPercent(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—'
  return `${(value * 100).toFixed(2)}%`
}

export function formatTime(value: string | null | undefined): string {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString()
}
