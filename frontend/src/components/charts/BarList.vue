<script setup lang="ts">
/** 横条排行：用于错误分类等"按次数排序"的分布，条宽按当前最大值归一。 */
import { computed } from 'vue'

export interface BarItem {
  label: string
  value: number
  color?: string
}

const props = withDefaults(
  defineProps<{
    items: BarItem[]
    /** 右侧附加百分比（按所有项之和计算） */
    showShare?: boolean
    defaultColor?: string
  }>(),
  { showShare: true, defaultColor: '#5d8af4' },
)

const total = computed(() => props.items.reduce((sum, item) => sum + Math.max(item.value, 0), 0))
const max = computed(() => Math.max(0, ...props.items.map((item) => item.value)))

function width(value: number): string {
  if (!max.value) return '0%'
  return `${Math.max((value / max.value) * 100, 2)}%`
}

function share(value: number): string {
  if (!total.value) return '0%'
  return `${((value / total.value) * 100).toFixed(1)}%`
}
</script>

<template>
  <div class="bar-list">
    <div v-if="!items.length" class="chart-empty">
      <slot name="empty">暂无数据</slot>
    </div>
    <template v-else>
      <div v-for="item in items" :key="item.label" class="row">
        <div class="row-head">
          <span class="label" :title="item.label">{{ item.label }}</span>
          <span class="value">
            {{ item.value.toLocaleString('zh-CN') }}
            <span v-if="showShare" class="share">· {{ share(item.value) }}</span>
          </span>
        </div>
        <div class="track">
          <span
            class="fill"
            :style="{ width: width(item.value), background: item.color ?? defaultColor }"
          />
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.bar-list {
  display: grid;
  gap: 14px;
}

.row-head {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  font-size: 12px;
  margin-bottom: 6px;
}

.label {
  color: #475569;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.value {
  color: #182230;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.share {
  color: #98a2b3;
  font-weight: 400;
}

.track {
  height: 6px;
  border-radius: 10px;
  background: #edf0f5;
  overflow: hidden;
}

.fill {
  display: block;
  height: 100%;
  border-radius: 10px;
}

.chart-empty {
  height: 120px;
  display: grid;
  place-items: center;
  color: #98a2b3;
  font-size: 12px;
  background: #fafbfd;
  border-radius: 8px;
}
</style>
