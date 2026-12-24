<script setup lang="ts">
import { ref, watch } from 'vue'

import { describeError } from '@/api/client'
import { setAgentAvatar, type Agent } from '@/api/endpoints'
import type { AgentAvatarKey } from '@/constants/agentAvatars'
import { AGENT_AVATARS, agentAvatarOption } from '@/constants/agentAvatars'
import AgentAvatar from '@/components/AgentAvatar.vue'

const props = defineProps<{ agent: Pick<Agent, 'id' | 'name' | 'avatar_key'> | null }>()
const emit = defineEmits<{ saved: [agent: Agent] }>()
const visible = defineModel<boolean>({ required: true })

const draft = ref<AgentAvatarKey | null>(null)
const saving = ref(false)
const error = ref<string | null>(null)
let saveLock = false

watch(
  () => [visible.value, props.agent?.id, props.agent?.avatar_key] as const,
  ([open, id], previous) => {
    if (saveLock || !open || !props.agent) {
      if (!open && !saveLock) draft.value = null
      return
    }
    if (!previous?.[0] || id !== previous[1] || props.agent.avatar_key !== previous[2]) {
      draft.value = agentAvatarOption(props.agent.avatar_key)?.key ?? null
      if (!previous?.[0] || id !== previous[1]) error.value = null
    }
  },
  { immediate: true },
)

function pick(key: AgentAvatarKey): void {
  if (!saving.value) draft.value = key
}

async function save(): Promise<void> {
  const agent = props.agent
  if (!agent || saveLock) return
  saveLock = true
  saving.value = true
  error.value = null
  try {
    const updated = await setAgentAvatar(agent.id, { avatar_key: draft.value })
    if (props.agent?.id === agent.id) {
      emit('saved', updated)
      visible.value = false
    }
  } catch (err) {
    error.value = describeError(err)
  } finally {
    saveLock = false
    saving.value = false
  }
}
</script>

<template>
  <el-dialog
    v-model="visible"
    :title="agent ? `头像 · ${agent.name}` : '选择头像'"
    width="520px"
    :close-on-click-modal="false"
    :close-on-press-escape="!saving"
    :show-close="!saving"
    append-to-body
  >
    <div class="avatar-preview">
      <AgentAvatar :avatar-key="draft" :size="48" />
      <div>
        <p class="preview-label">当前选择</p>
        <p class="preview-name">{{ agentAvatarOption(draft)?.label ?? '不使用头像（通用占位）' }}</p>
      </div>
      <el-button link type="primary" :disabled="saving || draft === null" @click="draft = null">清除头像</el-button>
    </div>
    <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" class="error-box" />
    <div class="avatar-grid" role="group" aria-label="内置头像">
      <button
        v-for="option in AGENT_AVATARS"
        :key="option.key"
        type="button"
        class="avatar-option"
        :class="{ selected: draft === option.key }"
        :aria-pressed="draft === option.key"
        :disabled="saving"
        :data-avatar-key="option.key"
        @click="pick(option.key)"
      >
        <AgentAvatar :avatar-key="option.key" :size="38" decorative />
        <span>{{ option.label }}</span>
      </button>
    </div>
    <p class="hint">头像只用于展示，保存后立即在广场生效，无需重新发布。</p>
    <template #footer>
      <el-button :disabled="saving" @click="visible = false">取消</el-button>
      <el-button type="primary" :loading="saving" :disabled="saving || !agent" @click="save">保存</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.avatar-preview {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 16px;
  padding: 12px;
  border: 1px solid #e7ecf3;
  border-radius: 10px;
  background: #f8fafc;
}
.avatar-preview > div {
  flex: 1;
  min-width: 0;
}
.preview-label,
.preview-name {
  margin: 0;
}
.preview-label {
  margin-bottom: 4px;
  color: #6b7486;
  font-size: 12px;
}
.preview-name {
  color: #263044;
  font-size: 14px;
}
.error-box {
  margin-bottom: 12px;
}
.avatar-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
}
.avatar-option {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 52px;
  padding: 7px 8px;
  border: 1px solid #e1e7ef;
  border-radius: 10px;
  background: #ffffff;
  color: #39465a;
  font: inherit;
  font-size: 13px;
  cursor: pointer;
  transition: border-color 0.15s, background-color 0.15s;
}
.avatar-option:hover:not(:disabled) {
  border-color: #b6c5f4;
}
.avatar-option.selected {
  border-color: #5d7de0;
  background: #f0f4ff;
  color: #2e4a9c;
  box-shadow: inset 0 0 0 1px #5d7de0;
}
.avatar-option:focus-visible {
  outline: 2px solid #4f7cff;
  outline-offset: 2px;
}
.avatar-option:disabled {
  cursor: default;
  opacity: 0.65;
}
.hint {
  margin: 12px 0 0;
  color: #6b7486;
  font-size: 12px;
  line-height: 1.6;
}
@media (max-width: 520px) {
  .avatar-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}
@media (prefers-reduced-motion: reduce) {
  .avatar-option {
    transition: none;
  }
}
</style>
