<script setup lang="ts">
import { computed } from 'vue'
import { User } from '@element-plus/icons-vue'

import { agentAvatarOption } from '@/constants/agentAvatars'

const props = withDefaults(defineProps<{ avatarKey?: string | null; size?: number; decorative?: boolean }>(), {
  avatarKey: null,
  size: 44,
  decorative: false,
})
const option = computed(() => agentAvatarOption(props.avatarKey))
</script>

<template>
  <span
    class="agent-avatar"
    :class="{ placeholder: !option }"
    :style="{
      width: `${size}px`,
      height: `${size}px`,
      '--avatar-tone': option?.tone ?? '#68758b',
      '--avatar-background': option?.background ?? '#f1f4f8',
    }"
    :role="decorative ? undefined : 'img'"
    :aria-label="decorative ? undefined : (option?.label ?? '未设置头像')"
    :aria-hidden="decorative ? 'true' : undefined"
    :data-avatar-key="option?.key"
  >
    <el-icon :size="Math.round(size * 0.52)" aria-hidden="true">
      <component :is="option?.icon ?? User" />
    </el-icon>
  </span>
</template>

<style scoped>
.agent-avatar {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  justify-content: center;
  border: 1px solid color-mix(in srgb, var(--avatar-tone) 14%, transparent);
  border-radius: 12px;
  color: var(--avatar-tone);
  background: var(--avatar-background);
  line-height: 1;
}
</style>
