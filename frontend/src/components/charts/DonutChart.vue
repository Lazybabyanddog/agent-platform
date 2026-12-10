<script setup lang="ts">
/** 环形占比图：SVG 描边分段绘制，中心显示总量，右侧图例给出数值。 */
import { computed } from 'vue'

export interface DonutSegment {
  label: string
  value: number
  color: string
}

const props = withDefaults(
  defineProps<{
    segments: DonutSegment[]
    centerValue?: string
    centerLabel?: string
    size?: number
    showLegend?: boolean
  }>(),
  { size: 150, centerValue: '', centerLabel: '', showLegend: true },
)

const radius = computed(() => props.size / 2 - 10)
const circumference = computed(() => 2 * Math.PI * radius.value)
const total = computed(() => props.segments.reduce((sum, item) => sum + Math.max(item.value, 0), 0))

const arcs = computed(() => {
  let cursor = 0
  return props.segments
    .filter((item) => item.value > 0)
    .map((item) => {
      const length = (item.value / total.value) * circumference.value
      const arc = {
        ...item,
        dasharray: `${length} ${circumference.value - length}`,
        dashoffset: -cursor,
      }
      cursor += length
      return arc
    })
})

function share(value: number): string {
  if (!total.value) return '0%'
  return `${((value / total.value) * 100).toFixed(1)}%`
}
</script>

<template>
  <div class="donut-chart">
    <div v-if="!total" class="chart-empty">
      <slot name="empty">暂无数据</slot>
    </div>
    <template v-else>
      <div class="ring" :style="{ width: `${size}px`, height: `${size}px` }">
        <svg :viewBox="`0 0 ${size} ${size}`" role="img">
          <g :transform="`rotate(-90 ${size / 2} ${size / 2})`">
            <circle
              :cx="size / 2"
              :cy="size / 2"
              :r="radius"
              fill="none"
              stroke="#eef1f6"
              :stroke-width="14"
            />
            <circle
              v-for="arc in arcs"
              :key="arc.label"
              :cx="size / 2"
              :cy="size / 2"
              :r="radius"
              fill="none"
              :stroke="arc.color"
              :stroke-width="14"
              :stroke-dasharray="arc.dasharray"
              :stroke-dashoffset="arc.dashoffset"
              stroke-linecap="butt"
            />
          </g>
        </svg>
        <div class="center">
          <div class="center-value">{{ centerValue }}</div>
          <div class="center-label">{{ centerLabel }}</div>
        </div>
      </div>
      <ul v-if="showLegend" class="legend">
        <li v-for="item in segments" :key="item.label">
          <i class="dot" :style="{ background: item.color }" />
          <span class="name">{{ item.label }}</span>
          <span class="value">{{ item.value.toLocaleString('zh-CN') }}</span>
          <span class="share">{{ share(item.value) }}</span>
        </li>
      </ul>
    </template>
  </div>
</template>

<style scoped>
.donut-chart {
  display: flex;
  align-items: center;
  gap: 26px;
  flex-wrap: wrap;
}

.ring {
  position: relative;
  flex-shrink: 0;
}

.ring svg {
  width: 100%;
  height: 100%;
}

.center {
  position: absolute;
  inset: 0;
  display: grid;
  place-content: center;
  text-align: center;
}

.center-value {
  font-size: 20px;
  font-weight: 700;
  color: #182230;
}

.center-label {
  font-size: 11px;
  color: #98a2b3;
}

.legend {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 10px;
  min-width: 190px;
}

.legend li {
  display: grid;
  grid-template-columns: 8px 1fr auto auto;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: #64748b;
}

.dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
}

.name {
  color: #475569;
}

.value {
  font-variant-numeric: tabular-nums;
  color: #182230;
  font-weight: 600;
}

.share {
  color: #98a2b3;
  font-variant-numeric: tabular-nums;
}

.chart-empty {
  width: 100%;
  height: 140px;
  display: grid;
  place-items: center;
  color: #98a2b3;
  font-size: 12px;
  background: #fafbfd;
  border-radius: 8px;
}
</style>
