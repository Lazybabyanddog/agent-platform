/**
 * 趋势桶按"浏览器本地日期"归并。
 *
 * 后端预聚合桶是 UTC 小时（`bucket_start` 形如 `2026-12-08T16:00:00Z`），
 * 直接截取字符串前 10 位会按 UTC 切日，在 +08:00 时区会整体错位 8 小时，
 * 所以必须先用 `Date` 换算到本地时区再取日期键。
 */
import type { TrendPoint } from '@/api/endpoints'

export interface DayBucket {
  /** 本地日期键：YYYY-MM-DD */
  key: string
  /** 展示用短标签：M/D */
  label: string
  total: number
  succeeded: number
  failed: number
  /** 桶内成功率：分母是桶内的终态运行量 */
  successRate: number
  tokens: number
}

interface BucketLike {
  bucket_start: string
  total: number
  succeeded: number
  failed: number
  input_tokens: number
  output_tokens: number
}

function localDayKey(at: Date): string {
  const year = at.getFullYear()
  const month = `${at.getMonth() + 1}`.padStart(2, '0')
  const day = `${at.getDate()}`.padStart(2, '0')
  return `${year}-${month}-${day}`
}

function dayLabel(at: Date): string {
  return `${at.getMonth() + 1}/${at.getDate()}`
}

function startOfLocalDay(at: Date): Date {
  return new Date(at.getFullYear(), at.getMonth(), at.getDate())
}

/**
 * 把小时桶折算成连续 N 天（含今天），缺失的日期补 0。
 *
 * `successRate` 用当日累加值重算，而不是对各桶比率求平均，避免少量运行的桶被放大。
 */
export function aggregateToLocalDays(
  points: BucketLike[] | TrendPoint[],
  options: { days?: number; now?: Date } = {},
): DayBucket[] {
  const days = options.days ?? 7
  const now = options.now ?? new Date()
  const today = startOfLocalDay(now)

  const buckets = new Map<string, DayBucket>()
  const ordered: DayBucket[] = []
  for (let offset = days - 1; offset >= 0; offset -= 1) {
    const day = new Date(today)
    day.setDate(today.getDate() - offset)
    const bucket: DayBucket = {
      key: localDayKey(day),
      label: dayLabel(day),
      total: 0,
      succeeded: 0,
      failed: 0,
      successRate: 0,
      tokens: 0,
    }
    buckets.set(bucket.key, bucket)
    ordered.push(bucket)
  }

  for (const point of points) {
    const at = new Date(point.bucket_start)
    if (Number.isNaN(at.getTime())) continue
    const bucket = buckets.get(localDayKey(at))
    if (!bucket) continue
    bucket.total += point.total
    bucket.succeeded += point.succeeded
    bucket.failed += point.failed
    bucket.tokens += point.input_tokens + point.output_tokens
  }

  for (const bucket of ordered) {
    bucket.successRate = bucket.total ? Math.round((bucket.succeeded / bucket.total) * 10000) / 10000 : 0
  }
  return ordered
}

/** 本地日界窗口：默认"今日 00:00 到此刻"，返回可直接传给接口的 ISO 字符串。 */
export function localDayWindow(now: Date = new Date()): { start: string; end: string } {
  const start = startOfLocalDay(now)
  const end = new Date(start)
  end.setDate(start.getDate() + 1)
  return { start: start.toISOString(), end: end.toISOString() }
}

/** 最近 N 小时窗口（含此刻）。 */
export function recentHoursWindow(hours: number, now: Date = new Date()): { start: string; end: string } {
  const end = new Date(now)
  const start = new Date(now.getTime() - hours * 60 * 60 * 1000)
  return { start: start.toISOString(), end: end.toISOString() }
}
