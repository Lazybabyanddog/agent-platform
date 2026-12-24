<script setup lang="ts">
import { ElMessage } from 'element-plus'
import { nextTick, ref, watch } from 'vue'

import { ApiError, describeError } from '@/api/client'
import {
  getAgentListingAccess,
  listDepartments,
  listRoles,
  listUsers,
  setAgentListingAccess,
  type ListingSubject,
  type ListingSubjectType,
} from '@/api/endpoints'
import { useSessionStore } from '@/stores/session'

const props = defineProps<{ agent: { id: string; code: string; name: string } | null; listed: boolean }>()
const visible = defineModel<boolean>({ required: true })
const session = useSessionStore()

const TYPES: ListingSubjectType[] = ['USER', 'ROLE', 'DEPARTMENT']
const TYPE_LABELS: Record<ListingSubjectType, string> = {
  USER: '用户',
  ROLE: '角色',
  DEPARTMENT: '部门',
}

interface SubjectOption {
  id: string
  label: string
  description?: string
}

const selected = ref<Record<ListingSubjectType, string[]>>({ USER: [], ROLE: [], DEPARTMENT: [] })
const options = ref<Record<ListingSubjectType, SubjectOption[]>>({ USER: [], ROLE: [], DEPARTMENT: [] })
const loading = ref(false)
const saving = ref(false)
const error = ref<string | null>(null)
const optionNotices = ref<Partial<Record<ListingSubjectType, string>>>({})
let loadToken = 0

const optionPermissions: Record<ListingSubjectType, string> = {
  USER: 'user:manage',
  ROLE: 'role:manage',
  DEPARTMENT: 'department:manage',
}

function optionList(type: ListingSubjectType): SubjectOption[] {
  const known = new Set(options.value[type].map((option) => option.id))
  const missing = selected.value[type]
    .filter((id) => !known.has(id))
    .map((id) => ({ id, label: `已选（${id}）` }))
  return [...options.value[type], ...missing]
}

async function load(): Promise<void> {
  const agent = props.agent
  if (!agent) return
  const token = ++loadToken
  loading.value = true
  error.value = null
  selected.value = { USER: [], ROLE: [], DEPARTMENT: [] }
  options.value = { USER: [], ROLE: [], DEPARTMENT: [] }
  optionNotices.value = {}

  const fetchOptions = async (type: ListingSubjectType, canRead: boolean): Promise<void> => {
    if (!canRead) {
      if (type !== 'USER') {
        const permission = optionPermissions[type]
        if (!session.can('agent:manage')) return
        optionNotices.value[type] = `当前账号缺少 ${permission} 权限，无法加载${TYPE_LABELS[type]}候选项；已选配置仍会保留。`
      }
      return
    }
    try {
      if (type === 'USER') {
        const response = await listUsers({ page_size: 100 })
        if (token !== loadToken) return
        if (response.total > response.items.length) {
          optionNotices.value[type] = `仅加载前 ${response.items.length} 位用户（共 ${response.total} 位）。`
        }
        options.value[type] = response.items.map((user) => ({
          id: user.id,
          label: user.display_name,
          description: user.email,
        }))
      } else if (type === 'ROLE') {
        const response = await listRoles()
        if (token !== loadToken) return
        options.value[type] = response.items.map((role) => ({
          id: role.id,
          label: role.name,
          description: role.code,
        }))
      } else {
        const response = await listDepartments()
        if (token !== loadToken) return
        options.value[type] = response.items.map((department) => ({
          id: department.id,
          label: department.name,
        }))
      }
    } catch (err) {
      if (token !== loadToken) return
      if (err instanceof ApiError && err.code === 'FORBIDDEN') {
        if (type !== 'USER') {
          optionNotices.value[type] = `当前账号无权加载${TYPE_LABELS[type]}候选项；已选配置仍会保留。`
        }
      } else if (type !== 'USER') {
        optionNotices.value[type] = `${TYPE_LABELS[type]}候选项加载失败：${describeError(err)}`
      }
    }
  }

  const optionsTask = Promise.all(
    (['USER', 'ROLE', 'DEPARTMENT'] as ListingSubjectType[]).map((type) =>
      fetchOptions(type, type === 'USER' ? session.can('user:manage') : session.can(optionPermissions[type])),
    ),
  )
  try {
    const access = await getAgentListingAccess(agent.id)
    if (token !== loadToken) return
    const next: Record<ListingSubjectType, string[]> = { USER: [], ROLE: [], DEPARTMENT: [] }
    for (const subject of access.subjects) {
      if (TYPES.includes(subject.type) && !next[subject.type].includes(subject.id)) {
        next[subject.type].push(subject.id)
      }
    }
    selected.value = next
  } catch (err) {
    if (token === loadToken) error.value = describeError(err)
  } finally {
    if (token === loadToken) {
      loading.value = false
      void optionsTask
    }
  }
}

async function save(): Promise<void> {
  const agent = props.agent
  if (!agent) return
  saving.value = true
  error.value = null
  try {
    const subjects: ListingSubject[] = TYPES.flatMap((type) =>
      selected.value[type].map((id) => ({ type, id })),
    )
    const result = await setAgentListingAccess(agent.id, subjects)
    if (props.agent?.id !== agent.id) return
    const saved = result.subjects.length === 0
    visible.value = false
    if (saved) {
      ElMessage.success('已恢复默认：具备 agent:read 的成员均可见')
    } else if (props.listed) {
      ElMessage.success('可见范围已保存')
    } else {
      ElMessage.success('可见范围已保存，上架后生效')
    }
  } catch (err) {
    error.value = describeError(err)
  } finally {
    saving.value = false
  }
}

watch(
  () => [visible.value, props.agent?.id] as const,
  async ([isOpen]) => {
    if (!isOpen) {
      loadToken += 1
      return
    }
    await nextTick()
    if (visible.value) await load()
  },
)

function closeOnEscape(): void {
  if (!saving.value) visible.value = false
}

defineExpose({ closeOnEscape })
</script>

<template>
  <el-dialog
    v-model="visible"
    :title="agent ? `可见范围 · ${agent.name}` : '可见范围'"
    width="620px"
    :close-on-click-modal="false"
    :close-on-press-escape="!saving"
    :show-close="!saving"
    append-to-body
    @closed="loadToken += 1"
  >
    <p class="hint">
      留空时默认对所有具备 <code>agent:read</code> 的成员可见；选择任意主体后，仅命中用户、角色或部门的成员可见。
    </p>
    <p v-if="agent && !listed" class="hint">该 Agent 当前已下架，配置可先保存，重新上架后生效。</p>
    <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" class="feedback" />
    <div v-loading="loading">
      <section v-for="type in TYPES" :key="type" class="subject-section">
        <div class="section-head">
          <h4>{{ TYPE_LABELS[type] }}<span class="selected-count">已选 {{ selected[type].length }}</span></h4>
          <el-button v-if="selected[type].length" link type="primary" :disabled="loading || saving" @click="selected[type] = []">
            清空{{ TYPE_LABELS[type] }}
          </el-button>
        </div>
        <el-alert v-if="optionNotices[type]" :title="optionNotices[type]" type="warning" show-icon :closable="false" class="feedback" />
        <el-select
          v-model="selected[type]"
          multiple
          filterable
          collapse-tags
          collapse-tags-tooltip
          :max-collapse-tags="3"
          :loading="loading"
          :disabled="loading || saving"
          :placeholder="`选择${TYPE_LABELS[type]}`"
          :aria-label="`可见${TYPE_LABELS[type]}`"
          class="subject-select"
        >
          <el-option
            v-for="option in optionList(type)"
            :key="`${type}:${option.id}`"
            :label="type === 'USER' ? `${option.label} (${option.id})` : option.label"
            :value="option.id"
          >
            <div class="option-row"><span>{{ option.label }}</span><span v-if="option.description" class="option-code">{{ option.description }}</span></div>
          </el-option>
        </el-select>
      </section>
    </div>
    <template #footer>
      <el-button :disabled="saving" @click="visible = false">取消</el-button>
      <el-button type="primary" :loading="saving" :disabled="loading || Boolean(error) || !agent" @click="save">
        保存
      </el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.hint {
  margin: 0 0 10px;
  font-size: 13px;
  line-height: 1.55;
  color: #606b80;
}

.hint code {
  color: #394b88;
}

.feedback {
  margin-bottom: 12px;
}

.subject-section + .subject-section {
  margin-top: 16px;
}

.section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  min-height: 28px;
}

.section-head h4 {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin: 0 0 8px;
  font-size: 14px;
}

.selected-count {
  font-size: 12px;
  font-weight: 400;
  color: #8a94a7;
}

.subject-select {
  width: 100%;
}

.option-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
}

.option-code {
  font-size: 12px;
  color: #8a94a7;
}
</style>
