<script setup lang="ts">
import { VARIABLE_TYPE_LABELS } from '@/utils/prompt'
import type { InvocationVariable } from '@/utils/invocation'

const props = defineProps<{
  variables: InvocationVariable[]
  /** 按变量名保存的表单文本；不做类型转换，提交前统一收敛。 */
  values: Record<string, string>
  /** 变量名 → 错误文案，前端校验与服务端 422 共用一份。 */
  errors: Record<string, string>
  disabled?: boolean
}>()

const emit = defineEmits<{
  (e: 'update', name: string, value: string): void
}>()

function isNumeric(variable: InvocationVariable): boolean {
  return variable.type === 'number' || variable.type === 'integer'
}

function typeLabel(variable: InvocationVariable): string {
  return VARIABLE_TYPE_LABELS[variable.type] ?? variable.type
}

function placeholderFor(variable: InvocationVariable): string {
  const type = typeLabel(variable)
  return variable.required ? `${type} · 必填` : type
}

function update(name: string, value: string | number | boolean | undefined): void {
  if (props.disabled) return
  emit('update', name, value === undefined || value === null ? '' : String(value))
}
</script>

<template>
  <el-form label-position="top" class="variable-form" @submit.prevent>
    <el-row :gutter="12">
      <el-col v-for="variable in variables" :key="variable.name" :xs="24" :sm="12" :md="8">
        <el-form-item
          :error="errors[variable.name] ?? ''"
          :required="variable.required"
          class="variable-item"
        >
          <template #label>
            <span class="variable-label">
              {{ variable.name }}
              <span class="variable-type">{{ typeLabel(variable) }}</span>
            </span>
          </template>

          <el-select
            v-if="variable.type === 'boolean'"
            :model-value="values[variable.name] ?? ''"
            :disabled="disabled"
            :placeholder="placeholderFor(variable)"
            class="full"
            @update:model-value="update(variable.name, $event)"
          >
            <el-option label="true" value="true" />
            <el-option label="false" value="false" />
          </el-select>

          <el-input
            v-else
            :model-value="values[variable.name] ?? ''"
            :type="isNumeric(variable) ? 'number' : 'text'"
            :disabled="disabled"
            :placeholder="placeholderFor(variable)"
            @update:model-value="update(variable.name, $event)"
          />

          <div v-if="variable.description" class="variable-desc">{{ variable.description }}</div>
        </el-form-item>
      </el-col>
    </el-row>
  </el-form>
</template>

<style scoped>
.variable-form {
  margin-bottom: 4px;
}

.variable-item {
  margin-bottom: 8px;
}

.variable-label {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
}

.variable-type {
  font-family: inherit;
  font-size: 11px;
  color: #9aa1b1;
}

.variable-desc {
  margin-top: 2px;
  font-size: 11px;
  color: #6b7280;
  line-height: 1.4;
}

.full {
  width: 100%;
}
</style>
