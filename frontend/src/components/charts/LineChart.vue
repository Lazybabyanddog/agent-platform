<script setup lang="ts">
/**
 * 轻量折线图：纯 SVG 绘制，不引入图表库。
 *
 * - 序列里的 `null` 表示该点无数据，线段在此断开（分位值缺失的桶不能画成 0）；
 * - 坐标按数据最大值自适应，只有一个点时画成水平线；
 * - 空数据时渲染 `empty` 插槽，不输出空坐标系。
 */
import { computed } from 'vue'

export interface ChartSeries {
  name: string
  color: string
  values: Array<number | null>
  /** 首条序列填充渐变面积，用作视觉主线 */
  area?: boolean
}

const props = withDefaults(
  defineProps<{
    series: ChartSeries[]
    labels: string[]
    height?: number
    showLegend?: boolean
  }>(),
  { height: 200, showLegend: true },
)

const VIEW_WIDTH = 600
const VIEW_HEIGHT = 160
const VERTICAL_PADDING = 8

let gradientSeed = 0
const gradientId = `line-chart-area-${(gradientSeed += 1)}`

const pointCount = computed(() =>
  Math.max(props.labels.length, ...props.series.map((item) => item.values.length), 1),
)

const hasData = computed(() =>
  props.series.some((item) => item.values.some((value) => typeof value === 'number')),
)

const maxValue = computed(() => {
  const values = props.series
    .flatMap((item) => item.values)
    .filter((value): value is number => typeof value === 'number')
  return values.length ? Math.max(...values) : 0
})

const scaleMax = computed(() => (maxValue.value > 0 ? maxValue.value * 1.15 : 1))

function toX(index: number): number {
  if (pointCount.value <= 1) return VIEW_WIDTH / 2
  return (index / (pointCount.value - 1)) * VIEW_WIDTH
}

function toY(value: number): number {
  const usable = VIEW_HEIGHT - VERTICAL_PADDING * 2
  return VERTICAL_PADDING + usable - (value / scaleMax.value) * usable
}

/** 把含 null 的序列切成多段，null 处断线。 */
function linePaths(values: Array<number | null>): string[] {
  const paths: string[] = []
  let current: string[] = []
  values.forEach((value, index) => {
    if (typeof value !== 'number') {
      if (current.length > 1) paths.push(current.join(' '))
      current = []
      return
    }
    current.push(`${current.length ? 'L' : 'M'}${toX(index).toFixed(2)},${toY(value).toFixed(2)}`)
  })
  if (current.length > 1) paths.push(current.join(' '))
  return paths
}

/** 点少时补圆点：只有单个数据点的序列否则画不出线，看起来像"没有数据"。 */
function dots(values: Array<number | null>): Array<{ x: number; y: number }> {
  if (pointCount.value > 8) return []
  return values
    .map((value, index) => ({ value, index }))
    .filter((item): item is { value: number; index: number } => typeof item.value === 'number')
    .map((item) => ({ x: toX(item.index), y: toY(item.value) }))
}

function areaPath(values: Array<number | null>): string | null {
  const points = values
    .map((value, index) => ({ index, value }))
    .filter((item): item is { index: number; value: number } => typeof item.value === 'number')
  if (points.length < 2) return null
  const top = points
    .map((item) => `${item === points[0] ? 'M' : 'L'}${toX(item.index).toFixed(2)},${toY(item.value).toFixed(2)}`)
    .join(' ')
  const last = points[points.length - 1]
  const first = points[0]
  return `${top} L${toX(last.index).toFixed(2)},${VIEW_HEIGHT} L${toX(first.index).toFixed(2)},${VIEW_HEIGHT} Z`
}

const gridLines = computed(() => [0.25, 0.5, 0.75, 1].map((ratio) => VIEW_HEIGHT * ratio))

/** 标签过多时抽稀，避免 24 个刻度挤在一起。 */
const visibleLabels = computed(() => {
  const total = props.labels.length
  if (!total) return [] as Array<{ index: number; text: string }>
  const step = Math.max(1, Math.ceil(total / 7))
  const picked: Array<{ index: number; text: string }> = []
  for (let index = 0; index < total; index += step) {
    picked.push({ index, text: props.labels[index] ?? '' })
  }
  return picked
})

function labelOffset(index: number): string {
  const ratio = pointCount.value <= 1 ? 0.5 : index / (pointCount.value - 1)
  return `${ratio * 100}%`
}
</script>

<template>
  <div class="line-chart">
    <div v-if="!hasData" class="chart-empty">
      <slot name="empty">暂无数据</slot>
    </div>
    <template v-else>
      <div class="plot" :style="{ height: `${height}px` }">
        <svg :viewBox="`0 0 ${VIEW_WIDTH} ${VIEW_HEIGHT}`" preserveAspectRatio="none" role="img">
          <defs>
            <linearGradient :id="gradientId" x1="0" x2="0" y1="0" y2="1">
              <stop offset="0" :stop-color="series.find((item) => item.area)?.color ?? series[0]?.color" stop-opacity="0.22" />
              <stop offset="1" :stop-color="series.find((item) => item.area)?.color ?? series[0]?.color" stop-opacity="0" />
            </linearGradient>
          </defs>
          <line
            v-for="line in gridLines"
            :key="line"
            :x1="0"
            :x2="VIEW_WIDTH"
            :y1="line"
            :y2="line"
            class="grid"
            vector-effect="non-scaling-stroke"
          />
          <template v-for="item in series" :key="item.name">
            <path
              v-if="item.area && areaPath(item.values)"
              :d="areaPath(item.values) ?? ''"
              :fill="`url(#${gradientId})`"
              stroke="none"
            />
            <path
              v-for="(path, index) in linePaths(item.values)"
              :key="`${item.name}-${index}`"
              :d="path"
              :stroke="item.color"
              fill="none"
              stroke-width="2"
              stroke-linecap="round"
              stroke-linejoin="round"
              vector-effect="non-scaling-stroke"
            />
            <circle
              v-for="(dot, index) in dots(item.values)"
              :key="`${item.name}-dot-${index}`"
              :cx="dot.x"
              :cy="dot.y"
              r="3"
              :fill="item.color"
            />
          </template>
        </svg>
      </div>
      <div class="axis">
        <span
          v-for="item in visibleLabels"
          :key="item.index"
          class="axis-label"
          :style="{ left: labelOffset(item.index) }"
        >
          {{ item.text }}
        </span>
      </div>
      <div v-if="showLegend" class="legend">
        <span v-for="item in series" :key="item.name" class="legend-item">
          <i class="dot" :style="{ background: item.color }" />{{ item.name }}
        </span>
      </div>
    </template>
  </div>
</template>

<style scoped>
.line-chart {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.plot {
  position: relative;
  width: 100%;
}

.plot svg {
  width: 100%;
  height: 100%;
  overflow: visible;
}

.grid {
  stroke: #e8edf4;
  stroke-width: 1;
  stroke-dasharray: 4 4;
}

.axis {
  position: relative;
  height: 16px;
}

.axis-label {
  position: absolute;
  transform: translateX(-50%);
  font-size: 11px;
  color: #98a2b3;
  white-space: nowrap;
}

.legend {
  display: flex;
  gap: 14px;
  flex-wrap: wrap;
  font-size: 11px;
  color: #718096;
}

.legend-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  display: inline-block;
}

.chart-empty {
  height: 160px;
  display: grid;
  place-items: center;
  color: #98a2b3;
  font-size: 12px;
  background: #fafbfd;
  border-radius: 8px;
}
</style>
