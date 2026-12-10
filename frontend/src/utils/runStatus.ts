/** 运行状态展示与操作可用性：映射表与后端 `RunStatus` 一一对应。 */
import type { RunStatus } from '@/api/endpoints'

export const RUN_STATUSES: RunStatus[] = [
  'PENDING',
  'QUEUED',
  'RUNNING',
  'WAITING',
  'SUCCESS',
  'FAILED',
  'CANCELLED',
]

const LABELS: Record<RunStatus, string> = {
  PENDING: '待执行',
  QUEUED: '排队中',
  RUNNING: '执行中',
  WAITING: '等待人工输入',
  SUCCESS: '成功',
  FAILED: '失败',
  CANCELLED: '已取消',
}

type TagType = 'primary' | 'success' | 'info' | 'warning' | 'danger'

const TYPES: Record<RunStatus, TagType> = {
  PENDING: 'info',
  QUEUED: 'info',
  RUNNING: 'primary',
  WAITING: 'warning',
  SUCCESS: 'success',
  FAILED: 'danger',
  CANCELLED: 'info',
}

export function runStatusLabel(status: string): string {
  return LABELS[status as RunStatus] ?? status
}

/** 图表用状态配色：终态用实色，在途用浅色，与 tag 语义保持一致。 */
export const RUN_STATUS_COLORS: Record<RunStatus, string> = {
  PENDING: '#cbd5e1',
  QUEUED: '#a5b4fc',
  RUNNING: '#5d8af4',
  WAITING: '#f59e0b',
  SUCCESS: '#22a06b',
  FAILED: '#e5484d',
  CANCELLED: '#98a2b3',
}

export function runStatusTagType(status: string): TagType {
  return TYPES[status as RunStatus] ?? 'info'
}

/** 终态：不会再有进度变化，取消/审批入口都不提供。 */
export function isRunTerminal(status: string): boolean {
  return status === 'SUCCESS' || status === 'FAILED' || status === 'CANCELLED'
}

/** 可取消：与后端 `mark_cancelled` / `request_cancel` 接受的状态保持一致。 */
export function isRunCancellable(status: string): boolean {
  return !isRunTerminal(status)
}

/** 进行中（含等待）：列表需要自动轮询刷新。 */
export function isRunActive(status: string): boolean {
  return !isRunTerminal(status)
}

export function formatTime(value: string | null | undefined): string {
  if (!value) return '—'
  const at = new Date(value)
  return Number.isNaN(at.getTime()) ? value : at.toLocaleString('zh-CN', { hour12: false })
}

/** 耗时优先用后端起止时间；未结束的运行按「至今」计。 */
export function formatDuration(startedAt: string | null | undefined, finishedAt: string | null | undefined): string {
  if (!startedAt) return '—'
  const start = new Date(startedAt).getTime()
  if (Number.isNaN(start)) return '—'
  const end = finishedAt ? new Date(finishedAt).getTime() : Date.now()
  if (Number.isNaN(end) || end < start) return '—'
  const ms = end - start
  if (ms < 1000) return `${ms}ms`
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)}s`
  const minutes = Math.floor(ms / 60_000)
  const seconds = Math.round((ms % 60_000) / 1000)
  return `${minutes}m${seconds}s`
}

export function shortId(value: string | null | undefined): string {
  if (!value) return '—'
  return value.length > 12 ? `${value.slice(0, 8)}…${value.slice(-4)}` : value
}
