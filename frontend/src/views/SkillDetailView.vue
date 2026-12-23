<script setup lang="ts">
import { ElMessage, ElMessageBox } from 'element-plus'
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { ApiError, describeError } from '@/api/client'
import {
  addSkillVersion,
  diffSkillVersions,
  getSkill,
  getSkillGrant,
  grantSkill,
  listSkillReferences,
  listSkillVersions,
  listTools,
  listToolVersions,
  previewSkillVersion,
  revokeSkill,
  updateSkillStatus,
  type RiskLevel,
  type Skill,
  type SkillGrant,
  type SkillPreview,
  type SkillReferences,
  type SkillStatus,
  type SkillVersion,
  type SkillVersionDiff,
} from '@/api/endpoints'
import { useSessionStore } from '@/stores/session'

const MAX_BODY_LENGTH = 16000
const MAX_TOOLS = 32

interface ToolVersionOption {
  id: string
  version_no: number
  risk_level: RiskLevel
  available: boolean
  reason: string | null
}

interface ToolOption {
  toolId: string
  toolCode: string
  toolName: string
  versions: ToolVersionOption[]
}

interface ToolRefView {
  toolId: string
  toolCode: string
  toolVersionId: string
  versionNo: number
  riskLevel: string
}

const route = useRoute()
const router = useRouter()
const session = useSessionStore()
const skillId = computed(() => String(route.params.skillId ?? ''))

const skill = ref<Skill | null>(null)
const versions = ref<SkillVersion[]>([])
const grant = ref<SkillGrant | null>(null)
const references = ref<SkillReferences | null>(null)
const toolOptions = ref<ToolOption[]>([])

const loading = ref(false)
const error = ref<string | null>(null)
const statusCode = ref<number | null>(null)
const activeTab = ref<'content' | 'references'>('content')

const canManage = computed(() => session.can('skill:manage'))
const sortedVersions = computed(() =>
  [...versions.value].sort((left, right) => right.version_no - left.version_no),
)
const latestVersion = computed(() => sortedVersions.value[0] ?? null)

const selectedVersionId = ref('')
const selectedVersion = computed(
  () => versions.value.find((item) => item.id === selectedVersionId.value) ?? null,
)

const body = ref('')
const loadMode = ref('always')
const toolVersionIds = ref<string[]>([])
const note = ref('')

const bodyError = ref('')
const loadModeError = ref('')
const toolsError = ref('')
const toolErrors = ref<Record<string, string>>({})
const saveError = ref<string | null>(null)
const saving = ref(false)

const preview = ref<SkillPreview | null>(null)
const previewLoading = ref(false)
const previewError = ref<string | null>(null)

const diffBaseId = ref('')
const diffTargetId = ref('')
const diff = ref<SkillVersionDiff | null>(null)
const diffLoading = ref(false)
const diffError = ref<string | null>(null)

const togglingStatus = ref(false)
const granting = ref(false)

function recordStr(item: Record<string, unknown>, key: string): string {
  const value = item[key]
  return typeof value === 'string' ? value : ''
}

function recordNum(item: Record<string, unknown>, key: string): number | null {
  const value = item[key]
  return typeof value === 'number' ? value : null
}

function toolRefVersionId(item: Record<string, unknown>): string {
  return recordStr(item, 'tool_version_id')
}

function signature(ids: string[]): string {
  return [...ids].sort().join('|')
}

function toToolRefView(item: Record<string, unknown>): ToolRefView {
  return {
    toolId: recordStr(item, 'tool_id'),
    toolCode: recordStr(item, 'tool_code'),
    toolVersionId: recordStr(item, 'tool_version_id'),
    versionNo: recordNum(item, 'version_no') ?? 0,
    riskLevel: recordStr(item, 'risk_level') || 'READ_ONLY',
  }
}

const selectedToolIds = computed(() => toolVersionIds.value)

/** 当前版本引用但已停用/未授权的工具仍保留在选择器中展示为不可用，避免静默丢失引用。 */
const visibleToolOptions = computed<ToolOption[]>(() => {
  const knownVersionIds = new Set(
    toolOptions.value.flatMap((tool) => tool.versions.map((item) => item.id)),
  )
  const extras: ToolOption[] = []
  for (const ref of selectedVersion.value?.tool_refs ?? []) {
    const view = toToolRefView(ref)
    if (!view.toolVersionId || knownVersionIds.has(view.toolVersionId)) continue
    extras.push({
      toolId: view.toolId,
      toolCode: view.toolCode || '未知工具',
      toolName: '',
      versions: [
        {
          id: view.toolVersionId,
          version_no: view.versionNo,
          risk_level: view.riskLevel as RiskLevel,
          available: false,
          reason: '工具已停用、未授权或已删除',
        },
      ],
    })
    knownVersionIds.add(view.toolVersionId)
  }
  return [...toolOptions.value, ...extras]
})

function selectedForTool(tool: ToolOption): string {
  const ids = new Set(tool.versions.map((item) => item.id))
  return toolVersionIds.value.find((id) => ids.has(id)) ?? ''
}

function selectedVersionForTool(tool: ToolOption): ToolVersionOption | null {
  const current = selectedForTool(tool)
  if (!current) return null
  return tool.versions.find((item) => item.id === current) ?? null
}

function toolErrorFor(tool: ToolOption): string {
  if (toolsError.value) return toolsError.value
  const current = selectedForTool(tool)
  if (current && toolErrors.value[current]) return toolErrors.value[current]
  for (const item of tool.versions) {
    if (toolErrors.value[item.id]) return toolErrors.value[item.id]
  }
  return ''
}

/** 相对最新版本是否有变更（无变更时禁止保存）。 */
const dirty = computed(() => {
  const latest = latestVersion.value
  if (!latest) return true
  return (
    body.value !== latest.body ||
    loadMode.value !== latest.load_mode ||
    signature(toolVersionIds.value) !==
      signature((latest.tool_refs ?? []).map(toolRefVersionId))
  )
})

/** 相对当前选中版本是否有未保存修改（仅用于切换基线时提醒）。 */
const baselineDirty = computed(() => {
  const base = selectedVersion.value
  if (!base) {
    return body.value !== '' || toolVersionIds.value.length > 0 || loadMode.value !== 'always'
  }
  return (
    body.value !== base.body ||
    loadMode.value !== base.load_mode ||
    signature(toolVersionIds.value) !==
      signature((base.tool_refs ?? []).map(toolRefVersionId))
  )
})

const bodyCharCount = computed(() => body.value.length)

function clearErrors(): void {
  bodyError.value = ''
  loadModeError.value = ''
  toolsError.value = ''
  toolErrors.value = {}
  saveError.value = null
}

function loadDraftFromVersion(version: SkillVersion | null): void {
  body.value = version?.body ?? ''
  loadMode.value = version?.load_mode || 'always'
  toolVersionIds.value = (version?.tool_refs ?? []).map(toolRefVersionId).filter(Boolean)
  note.value = ''
  clearErrors()
  preview.value = null
  previewError.value = null
}

function statusLabel(status: SkillStatus): string {
  if (status === 'ACTIVE') return '启用中'
  if (status === 'DISABLED') return '已停用'
  return '草稿'
}

function statusType(status: SkillStatus): 'success' | 'info' | 'warning' {
  if (status === 'ACTIVE') return 'success'
  if (status === 'DISABLED') return 'warning'
  return 'info'
}

function riskType(risk: RiskLevel | string | null): 'success' | 'warning' | 'danger' | 'info' {
  if (risk === 'HIGH') return 'danger'
  if (risk === 'WRITE') return 'warning'
  if (risk === 'READ_ONLY') return 'success'
  return 'info'
}

function formatTime(value: string | null): string {
  return value ? new Date(value).toLocaleString() : '—'
}

function short(value: string): string {
  return value.length > 8 ? value.slice(0, 8) : value
}

function versionLabel(versionId: string): string {
  const matched = versions.value.find((item) => item.id === versionId)
  return matched ? `v${matched.version_no}` : short(versionId)
}

async function buildToolOptions(): Promise<ToolOption[]> {
  const tools = await listTools()
  const eligible = tools.filter((tool) => tool.status === 'ACTIVE' && tool.granted)
  return Promise.all(
    eligible.map(async (tool) => {
      const list = await listToolVersions(tool.id)
      return {
        toolId: tool.id,
        toolCode: tool.code,
        toolName: tool.name,
        versions: [...list]
          .sort((left, right) => right.version_no - left.version_no)
          .map((item) => ({
            id: item.id,
            version_no: item.version_no,
            risk_level: item.risk_level,
            available: true,
            reason: null,
          })),
      }
    }),
  )
}

function resetDiffSelection(): void {
  const list = sortedVersions.value
  diffTargetId.value = list[0]?.id ?? ''
  diffBaseId.value = list[1]?.id ?? list[0]?.id ?? ''
  diff.value = null
  diffError.value = null
}

async function load(): Promise<void> {
  loading.value = true
  error.value = null
  statusCode.value = null
  try {
    const [skillData, versionData, grantData, referenceData, options] = await Promise.all([
      getSkill(skillId.value),
      listSkillVersions(skillId.value),
      getSkillGrant(skillId.value),
      listSkillReferences(skillId.value),
      buildToolOptions(),
    ])
    skill.value = skillData
    versions.value = versionData
    grant.value = grantData
    references.value = referenceData
    toolOptions.value = options

    const preferred = sortedVersions.value[0] ?? null
    selectedVersionId.value = preferred?.id ?? ''
    loadDraftFromVersion(preferred)
    resetDiffSelection()
  } catch (err) {
    if (err instanceof ApiError) statusCode.value = err.status
    error.value = describeError(err)
  } finally {
    loading.value = false
  }
}

async function selectVersion(version: SkillVersion): Promise<void> {
  if (version.id === selectedVersionId.value) return
  if (canManage.value && baselineDirty.value) {
    try {
      await ElMessageBox.confirm(
        '切换版本会丢弃当前未保存的修改，是否继续？',
        '未保存的修改',
        { type: 'warning', confirmButtonText: '丢弃并切换', cancelButtonText: '取消' },
      )
    } catch {
      return
    }
  }
  selectedVersionId.value = version.id
  loadDraftFromVersion(version)
}

function onVersionRowClick(row: SkillVersion): void {
  void selectVersion(row)
}

function onToolVersionChange(tool: ToolOption, value: unknown): void {
  if (!canManage.value) return
  const versionId = typeof value === 'string' ? value : ''
  const withoutTool = toolVersionIds.value.filter(
    (id) => !tool.versions.some((item) => item.id === id),
  )
  if (versionId && !withoutTool.includes(versionId)) {
    if (withoutTool.length >= MAX_TOOLS) {
      ElMessage.warning(`最多引用 ${MAX_TOOLS} 个工具版本，请先移除其他工具`)
      return
    }
    withoutTool.push(versionId)
  }
  toolVersionIds.value = withoutTool
  toolsError.value = ''
  toolErrors.value = {}
}

async function saveVersion(): Promise<void> {
  if (!canManage.value || saving.value) return
  clearErrors()
  if (!body.value.trim()) {
    bodyError.value = '请输入 Skill 正文'
    return
  }
  if (bodyCharCount.value > MAX_BODY_LENGTH) {
    bodyError.value = `正文不能超过 ${MAX_BODY_LENGTH} 字符`
    return
  }
  if (toolVersionIds.value.length > MAX_TOOLS) {
    toolsError.value = `最多引用 ${MAX_TOOLS} 个工具版本`
    return
  }
  if (latestVersion.value && !dirty.value) {
    ElMessage.info('与最新版本没有差异，无需保存')
    return
  }

  saving.value = true
  try {
    const previousLatestId = latestVersion.value?.id ?? null
    const created = await addSkillVersion(skillId.value, {
      body: body.value,
      tool_version_ids: toolVersionIds.value,
      load_mode: loadMode.value,
      note: note.value.trim() || null,
    })
    const [skillData, versionData, grantData, referenceData] = await Promise.all([
      getSkill(skillId.value),
      listSkillVersions(skillId.value),
      getSkillGrant(skillId.value),
      listSkillReferences(skillId.value),
    ])
    skill.value = skillData
    versions.value = versionData
    grant.value = grantData
    references.value = referenceData
    selectedVersionId.value = created.id
    loadDraftFromVersion(created)
    if (previousLatestId) diffBaseId.value = previousLatestId
    diffTargetId.value = created.id
    diff.value = null
    diffError.value = null
    ElMessage.success(`已保存为 v${created.version_no}`)
  } catch (err) {
    handleSaveError(err)
  } finally {
    saving.value = false
  }
}

function handleSaveError(err: unknown): void {
  if (err instanceof ApiError) {
    if (err.code === 'SKILL_VERSION_UNCHANGED') {
      saveError.value = '与最新版本没有差异，未生成新版本'
      return
    }
    if (err.code === 'VALIDATION_FAILED') {
      const unmapped: string[] = []
      for (const detail of err.details) {
        const field = detail.field ?? ''
        const reason = detail.reason ?? '不合法'
        if (field === 'body') {
          bodyError.value = reason
        } else if (field === 'load_mode') {
          loadModeError.value = reason
        } else if (field === 'tool_version_ids') {
          if (detail.resource_id) {
            const prefix = detail.tool_code ? `工具 ${detail.tool_code}：` : ''
            toolErrors.value = {
              ...toolErrors.value,
              [detail.resource_id]: `${prefix}${reason}`,
            }
          } else {
            toolsError.value = reason
          }
        } else if (field === 'scripts' || field === 'attachments') {
          unmapped.push(`平台不托管脚本或附件资源（${field}：${reason}）`)
        } else {
          unmapped.push(`${field || '请求'}：${reason}`)
        }
      }
      if (unmapped.length) {
        saveError.value = unmapped.join('；')
      } else if (
        !bodyError.value &&
        !loadModeError.value &&
        !toolsError.value &&
        !Object.keys(toolErrors.value).length
      ) {
        saveError.value = '保存失败，请检查正文与工具引用'
      }
      return
    }
  }
  saveError.value = describeError(err)
}

async function runPreview(): Promise<void> {
  const version = selectedVersion.value
  if (!version) {
    previewError.value = '还没有可预览的版本，请先保存 v1'
    return
  }
  previewLoading.value = true
  previewError.value = null
  preview.value = null
  try {
    preview.value = await previewSkillVersion(skillId.value, version.id)
  } catch (err) {
    previewError.value = describeError(err)
  } finally {
    previewLoading.value = false
  }
}

async function compareVersions(): Promise<void> {
  diff.value = null
  diffError.value = null
  if (!diffBaseId.value || !diffTargetId.value) {
    diffError.value = '请选择两个版本'
    return
  }
  diffLoading.value = true
  try {
    diff.value = await diffSkillVersions(diffBaseId.value, diffTargetId.value)
  } catch (err) {
    diffError.value = describeError(err)
  } finally {
    diffLoading.value = false
  }
}

const diffToolsAdded = computed<ToolRefView[]>(() =>
  (diff.value?.tools_added ?? []).map(toToolRefView),
)
const diffToolsRemoved = computed<ToolRefView[]>(() =>
  (diff.value?.tools_removed ?? []).map(toToolRefView),
)
const diffToolsChanged = computed(() =>
  (diff.value?.tools_changed ?? []).map((item) => ({
    toolCode: recordStr(item, 'tool_code'),
    base: toToolRefView((item.base ?? {}) as Record<string, unknown>),
    target: toToolRefView((item.target ?? {}) as Record<string, unknown>),
  })),
)

async function toggleStatus(activate: boolean): Promise<void> {
  if (!skill.value || togglingStatus.value) return
  if (!activate) {
    try {
      await ElMessageBox.confirm(
        '停用后，引用该 Skill 的 Agent 版本将无法发布或试调，确认停用？',
        '停用 Skill',
        { type: 'warning', confirmButtonText: '停用', cancelButtonText: '取消' },
      )
    } catch {
      return
    }
  }
  togglingStatus.value = true
  try {
    skill.value = await updateSkillStatus(skillId.value, {
      status: activate ? 'ACTIVE' : 'DISABLED',
    })
    references.value = await listSkillReferences(skillId.value)
    ElMessage.success(activate ? 'Skill 已启用' : 'Skill 已停用')
  } catch (err) {
    error.value = describeError(err)
  } finally {
    togglingStatus.value = false
  }
}

async function toggleGrant(): Promise<void> {
  if (!skill.value || !grant.value || granting.value) return
  if (grant.value.granted) {
    let latestRefs: SkillReferences
    try {
      latestRefs = await listSkillReferences(skillId.value)
      references.value = latestRefs
    } catch (err) {
      error.value = describeError(err)
      return
    }
    const environments = latestRefs.affected_environments ?? []
    const envText = environments.length
      ? `将影响已发布环境：${environments.join('、')}。`
      : '当前没有已发布版本引用它。'
    const countText = latestRefs.items.length ? `共 ${latestRefs.items.length} 个 Agent 版本引用。` : ''
    try {
      await ElMessageBox.confirm(
        `撤销后，引用该 Skill 的 Agent 版本将无法发布或试调。${envText}${countText}确认撤销？`,
        '撤销授权',
        { type: 'warning', confirmButtonText: '撤销授权', cancelButtonText: '取消' },
      )
    } catch {
      return
    }
  }

  granting.value = true
  try {
    if (grant.value.granted) {
      await revokeSkill(skillId.value)
      ElMessage.success('已撤销授权，该 Skill 不可被 Agent 绑定')
    } else {
      await grantSkill(skillId.value)
      ElMessage.success('已授权给本租户，可用于 Agent 挂载')
    }
  } catch (err) {
    error.value = describeError(err)
  } finally {
    try {
      const [skillData, grantData, referenceData] = await Promise.all([
        getSkill(skillId.value),
        getSkillGrant(skillId.value),
        listSkillReferences(skillId.value),
      ])
      skill.value = skillData
      grant.value = grantData
      references.value = referenceData
    } catch (err) {
      error.value = describeError(err)
    }
    granting.value = false
  }
}

onMounted(load)
</script>

<template>
  <div v-loading="loading">
    <el-page-header class="breadcrumb" @back="router.push('/skills')">
      <template #content>
        <span class="title">{{ skill?.name ?? 'Skill 详情' }}</span>
        <el-tag v-if="skill" class="tag" size="small" effect="plain">{{ skill.code }}</el-tag>
        <el-tag v-if="skill" class="tag" size="small" :type="statusType(skill.status)">
          {{ statusLabel(skill.status) }}
        </el-tag>
      </template>
      <template #extra>
        <div v-if="skill" class="head-actions">
          <el-switch
            v-if="canManage && skill.status !== 'DRAFT'"
            :model-value="skill.status === 'ACTIVE'"
            :loading="togglingStatus"
            inline-prompt
            active-text="启用"
            inactive-text="停用"
            @change="(value: boolean) => toggleStatus(value)"
          />
          <el-button :loading="loading" @click="load">刷新</el-button>
        </div>
      </template>
    </el-page-header>

    <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" class="alert" />

    <el-result
      v-if="!loading && !skill && error"
      :icon="statusCode === 403 ? 'warning' : 'error'"
      :title="statusCode === 403 ? '没有访问权限' : 'Skill 不存在'"
      :sub-title="
        statusCode === 403 ? '当前账号缺少 skill:read 权限。' : '请返回列表确认 Skill 仍存在。'
      "
    >
      <template #extra>
        <el-button @click="router.push('/skills')">返回 Skill 列表</el-button>
      </template>
    </el-result>

    <template v-if="skill">
      <el-card shadow="never" class="summary">
        <el-descriptions :column="4" size="small">
          <el-descriptions-item label="编码">{{ skill.code }}</el-descriptions-item>
          <el-descriptions-item label="名称">{{ skill.name }}</el-descriptions-item>
          <el-descriptions-item label="状态">
            <el-tag :type="statusType(skill.status)" size="small">
              {{ statusLabel(skill.status) }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="授权状态">
            <el-tag :type="skill.granted ? 'success' : 'info'" size="small">
              {{ skill.granted ? '已授权' : '未授权' }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="最新版本">
            {{ skill.latest_version_no === null ? '—' : `v${skill.latest_version_no}` }}
          </el-descriptions-item>
          <el-descriptions-item label="聚合风险">
            <el-tag v-if="skill.risk_level" :type="riskType(skill.risk_level)" size="small">
              {{ skill.risk_level }}
            </el-tag>
            <span v-else class="muted">无版本</span>
          </el-descriptions-item>
          <el-descriptions-item label="引用数">{{ skill.reference_count }}</el-descriptions-item>
          <el-descriptions-item label="更新时间">{{ formatTime(skill.updated_at) }}</el-descriptions-item>
          <el-descriptions-item label="触发描述" :span="4">
            {{ skill.description }}
          </el-descriptions-item>
        </el-descriptions>
      </el-card>

      <el-alert
        v-if="skill.status === 'DISABLED'"
        title="该 Skill 已停用：引用它的 Agent 版本无法发布，试调会被拒绝。"
        type="warning"
        show-icon
        :closable="false"
        class="alert"
      />
      <el-alert
        v-else-if="!skill.granted"
        title="该 Skill 尚未授权给本租户：Agent 无法挂载它，但正文与工具引用仍可编辑并保存新版本。"
        type="info"
        show-icon
        :closable="false"
        class="alert"
      />
      <el-alert
        v-if="!canManage"
        title="当前账号没有 skill:manage 权限：正文、工具选择与保存均为只读。"
        type="info"
        show-icon
        :closable="false"
        class="alert"
      />

      <el-tabs v-model="activeTab">
        <el-tab-pane label="正文与版本" name="content">
          <el-row :gutter="16">
            <el-col :span="15">
              <el-card shadow="never">
                <template #header>
                  <div class="card-head">
                    <span>
                      {{ selectedVersion ? `编辑基线 v${selectedVersion.version_no}` : '首个版本' }}
                      <el-tag
                        v-if="canManage && latestVersion && dirty"
                        size="small"
                        type="warning"
                        class="tag"
                      >
                        有改动
                      </el-tag>
                    </span>
                    <div class="version-actions">
                      <el-input
                        v-if="canManage"
                        v-model="note"
                        placeholder="版本备注（可选）"
                        size="small"
                        maxlength="500"
                        class="note-input"
                      />
                      <el-button
                        v-if="canManage"
                        type="primary"
                        size="small"
                        :loading="saving"
                        :disabled="!!latestVersion && !dirty"
                        @click="saveVersion"
                      >
                        保存为新版本
                      </el-button>
                    </div>
                  </div>
                </template>

                <el-alert
                  v-if="saveError"
                  :title="saveError"
                  type="error"
                  show-icon
                  class="alert"
                  @close="saveError = null"
                />

                <div class="field-block">
                  <div class="field-head">
                    <span class="field-label">正文</span>
                    <span class="muted">{{ bodyCharCount }} / {{ MAX_BODY_LENGTH }} 字符</span>
                  </div>
                  <el-input
                    v-model="body"
                    type="textarea"
                    :autosize="{ minRows: 10, maxRows: 24 }"
                    :maxlength="MAX_BODY_LENGTH"
                    :readonly="!canManage"
                    placeholder="编写 Skill 的操作说明与知识正文，将以纯文本注入执行上下文"
                    @input="bodyError = ''"
                  />
                  <div v-if="bodyError" class="error-text">{{ bodyError }}</div>
                </div>

                <div class="field-block">
                  <div class="field-head">
                    <span class="field-label">加载模式</span>
                  </div>
                  <el-select
                    v-model="loadMode"
                    :disabled="!canManage"
                    size="small"
                    class="load-mode-select"
                  >
                    <el-option label="always（常驻注入）" value="always" />
                  </el-select>
                  <div v-if="loadModeError" class="error-text">{{ loadModeError }}</div>
                </div>

                <div class="field-block">
                  <div class="field-head">
                    <span class="field-label">工具引用</span>
                    <span class="muted">
                      已选 {{ toolVersionIds.length }} / {{ MAX_TOOLS }}；
                      仅列出本租户已授权且可用的工具，同一工具只允许选一个版本
                    </span>
                  </div>
                  <div v-if="toolsError" class="error-text">{{ toolsError }}</div>
                  <el-empty
                    v-if="!visibleToolOptions.length"
                    description="没有可引用的已授权工具。"
                    :image-size="60"
                  />
                  <el-table
                    v-else
                    :data="visibleToolOptions"
                    size="small"
                    row-key="toolId"
                    class="tool-table"
                  >
                    <el-table-column label="工具" min-width="180">
                      <template #default="{ row }">
                        <span class="mono">{{ row.toolCode }}</span>
                        <span v-if="row.toolName" class="muted tool-name">{{ row.toolName }}</span>
                      </template>
                    </el-table-column>
                    <el-table-column label="引用版本与风险" min-width="280">
                      <template #default="{ row }">
                        <el-select
                          :model-value="selectedForTool(row)"
                          size="small"
                          clearable
                          class="tool-select"
                          placeholder="不引用"
                          :disabled="!canManage"
                          @change="(value: unknown) => onToolVersionChange(row, value)"
                        >
                          <el-option
                            v-for="item in row.versions"
                            :key="item.id"
                            :value="item.id"
                            :label="
                              `v${item.version_no} · ${item.risk_level}` +
                              (item.available ? '' : '（不可用）') +
                              (toolErrors[item.id] ? ` · ${toolErrors[item.id]}` : '')
                            "
                            :disabled="!item.available"
                          />
                        </el-select>
                        <div
                          v-if="selectedVersionForTool(row) && !selectedVersionForTool(row)?.available"
                          class="error-text"
                        >
                          引用的工具不可用：{{ selectedVersionForTool(row)?.reason ?? '已停用或未授权' }}
                        </div>
                        <div v-if="toolErrorFor(row)" class="error-text">{{ toolErrorFor(row) }}</div>
                        <el-tag
                          v-else-if="selectedVersionForTool(row)"
                          size="small"
                          :type="riskType(selectedVersionForTool(row)?.risk_level ?? null)"
                        >
                          {{ selectedVersionForTool(row)?.risk_level }}
                        </el-tag>
                      </template>
                    </el-table-column>
                  </el-table>
                  <p v-if="selectedToolIds.length" class="page-hint">
                    当前选中的工具版本将随该 Skill 一并带入 Agent 执行上下文。
                  </p>
                </div>
              </el-card>
            </el-col>

            <el-col :span="9">
              <el-card shadow="never">
                <template #header>
                  <div class="card-head">
                    <span class="panel-title">版本历史</span>
                    <span class="muted">{{ versions.length }} 个版本</span>
                  </div>
                </template>
                <el-empty v-if="!versions.length" description="还没有版本" :image-size="60" />
                <el-table
                  v-else
                  :data="sortedVersions"
                  size="small"
                  row-key="id"
                  highlight-current-row
                  :current-row-key="selectedVersionId"
                  @row-click="onVersionRowClick"
                >
                  <el-table-column label="版本" width="70">
                    <template #default="{ row }">v{{ row.version_no }}</template>
                  </el-table-column>
                  <el-table-column label="备注" min-width="120" show-overflow-tooltip>
                    <template #default="{ row }">{{ row.note ?? '—' }}</template>
                  </el-table-column>
                  <el-table-column label="风险" width="100">
                    <template #default="{ row }">
                      <el-tag :type="riskType(row.risk_level)" size="small">
                        {{ row.risk_level }}
                      </el-tag>
                    </template>
                  </el-table-column>
                  <el-table-column label="保存时间" min-width="130">
                    <template #default="{ row }">{{ formatTime(row.created_at) }}</template>
                  </el-table-column>
                </el-table>
                <p class="hint">点击行切换编辑基线；修改后保存生成新版本，历史版本不可变。</p>
              </el-card>

              <el-card shadow="never" class="panel-gap">
                <template #header>
                  <div class="card-head">
                    <span class="panel-title">注入预览</span>
                    <div class="version-actions">
                      <span v-if="selectedVersion" class="muted">
                        v{{ selectedVersion.version_no }}
                      </span>
                      <el-button
                        size="small"
                        type="primary"
                        :loading="previewLoading"
                        :disabled="!selectedVersion"
                        @click="runPreview"
                      >
                        预览注入
                      </el-button>
                    </div>
                  </div>
                </template>
                <p class="page-hint">只读预览当前选中版本：不发起执行、不产生运行记录。</p>
                <el-alert
                  v-if="previewError"
                  :title="previewError"
                  type="error"
                  show-icon
                  :closable="false"
                  class="alert"
                />
                <template v-if="preview">
                  <div class="preview-meta">
                    <el-tag :type="preview.available ? 'success' : 'danger'" size="small">
                      {{ preview.available ? '可注入' : '存在不可用项' }}
                    </el-tag>
                    <span class="muted">字符数：{{ preview.char_count }}</span>
                    <span class="muted">工具：{{ preview.tools.length }} 个</span>
                  </div>
                  <el-alert
                    v-if="preview.problems.length"
                    title="该版本存在不可用项，未生成注入文本："
                    type="error"
                    show-icon
                    :closable="false"
                    class="alert"
                  >
                    <ul class="problem-list">
                      <li v-for="(problem, index) in preview.problems" :key="index">
                        {{
                          [problem.field, problem.tool_code, problem.reason]
                            .filter(Boolean)
                            .join(' · ')
                        }}
                      </li>
                    </ul>
                  </el-alert>
                  <template v-if="preview.available">
                    <pre class="preview-text">{{ preview.text }}</pre>
                    <div class="preview-tools">
                      <div class="field-label">展开工具清单</div>
                      <el-table
                        v-if="preview.tools.length"
                        :data="preview.tools"
                        size="small"
                      >
                        <el-table-column label="工具" min-width="120">
                          <template #default="{ row }">
                            <span class="mono">{{ row.tool_code }}</span>
                          </template>
                        </el-table-column>
                        <el-table-column label="版本" width="70">
                          <template #default="{ row }">v{{ row.version_no }}</template>
                        </el-table-column>
                        <el-table-column label="风险" width="100">
                          <template #default="{ row }">
                            <el-tag :type="riskType(row.risk_level)" size="small">
                              {{ row.risk_level }}
                            </el-tag>
                          </template>
                        </el-table-column>
                        <el-table-column label="来源" width="150">
                          <template #default="{ row }">
                            <el-tag size="small" type="info">{{ row.source }}</el-tag>
                          </template>
                        </el-table-column>
                      </el-table>
                      <p v-else class="page-hint">该版本没有引用工具。</p>
                    </div>
                  </template>
                </template>
              </el-card>
            </el-col>
          </el-row>

          <el-card shadow="never" class="panel-gap">
            <template #header>
              <div class="card-head">
                <span class="panel-title">版本对比</span>
                <div v-if="sortedVersions.length >= 2" class="version-actions">
                  <el-select
                    v-model="diffBaseId"
                    size="small"
                    placeholder="基线版本"
                    class="version-select"
                  >
                    <el-option
                      v-for="item in sortedVersions"
                      :key="item.id"
                      :label="`v${item.version_no}`"
                      :value="item.id"
                    />
                  </el-select>
                  <span class="arrow">→</span>
                  <el-select
                    v-model="diffTargetId"
                    size="small"
                    placeholder="目标版本"
                    class="version-select"
                  >
                    <el-option
                      v-for="item in sortedVersions"
                      :key="item.id"
                      :label="`v${item.version_no}`"
                      :value="item.id"
                    />
                  </el-select>
                  <el-button
                    type="primary"
                    size="small"
                    :loading="diffLoading"
                    @click="compareVersions"
                  >
                    对比
                  </el-button>
                </div>
              </div>
            </template>
            <p v-if="sortedVersions.length < 2" class="page-hint">至少需要两个版本才能对比。</p>
            <el-alert
              v-if="diffError"
              :title="diffError"
              type="error"
              show-icon
              :closable="false"
              class="alert"
            />
            <template v-if="diff">
              <div class="diff-summary">
                <el-tag :type="diff.identical ? 'success' : 'warning'" size="small">
                  {{ diff.identical ? '无差异' : '存在差异' }}
                </el-tag>
                <span class="page-hint">
                  v{{ diff.base_version_no }} → v{{ diff.target_version_no }}
                </span>
                <el-tag
                  v-if="diff.risk_level.changed"
                  size="small"
                  :type="riskType(String(diff.risk_level.target))"
                >
                  风险 {{ diff.risk_level.base }} → {{ diff.risk_level.target }}
                </el-tag>
              </div>

              <template v-if="!diff.identical">
                <div class="diff-block">
                  <div class="diff-title">正文变更</div>
                  <p v-if="!diff.body_changed" class="page-hint">正文没有变化。</p>
                  <el-row v-else :gutter="12">
                    <el-col :span="12">
                      <div class="side-label">基线 v{{ diff.base_version_no }}</div>
                      <pre class="side-content">{{ diff.body_base || '—' }}</pre>
                    </el-col>
                    <el-col :span="12">
                      <div class="side-label">目标 v{{ diff.target_version_no }}</div>
                      <pre class="side-content">{{ diff.body_target || '—' }}</pre>
                    </el-col>
                  </el-row>
                </div>

                <div class="diff-block">
                  <div class="diff-title">工具变更</div>
                  <div class="tag-row">
                    <span class="tag-label">新增</span>
                    <el-tag
                      v-for="item in diffToolsAdded"
                      :key="`add-${item.toolCode || item.toolVersionId}`"
                      type="success"
                    >
                      {{ item.toolCode }} v{{ item.versionNo }} · {{ item.riskLevel }}
                    </el-tag>
                    <span v-if="!diffToolsAdded.length" class="page-hint">无</span>
                  </div>
                  <div class="tag-row">
                    <span class="tag-label">移除</span>
                    <el-tag
                      v-for="item in diffToolsRemoved"
                      :key="`del-${item.toolCode || item.toolVersionId}`"
                      type="danger"
                    >
                      {{ item.toolCode }} v{{ item.versionNo }} · {{ item.riskLevel }}
                    </el-tag>
                    <span v-if="!diffToolsRemoved.length" class="page-hint">无</span>
                  </div>
                  <div
                    v-for="change in diffToolsChanged"
                    :key="`chg-${change.toolCode || change.target.toolVersionId}`"
                    class="change-row"
                  >
                    <code>{{ change.toolCode }}</code>
                    <el-tag size="small" type="warning">版本变更</el-tag>
                    <span class="muted">
                      v{{ change.base.versionNo }}（{{ change.base.riskLevel }}）→ v{{
                        change.target.versionNo
                      }}（{{ change.target.riskLevel }}）
                    </span>
                  </div>
                  <p
                    v-if="
                      !diffToolsAdded.length &&
                      !diffToolsRemoved.length &&
                      !diffToolsChanged.length
                    "
                    class="page-hint"
                  >
                    工具引用没有变化。
                  </p>
                </div>
              </template>
            </template>
            <p v-else-if="sortedVersions.length >= 2 && !diffError" class="page-hint">
              选择两个版本后点击「对比」。
            </p>
          </el-card>
        </el-tab-pane>

        <el-tab-pane label="引用方与授权" name="references">
          <el-card shadow="never" class="panel-gap">
            <template #header>
              <div class="card-head">
                <span class="panel-title">授权管理</span>
                <div class="version-actions">
                  <el-tag :type="grant?.granted ? 'success' : 'info'" size="small">
                    {{ grant?.granted ? '已授权' : '未授权' }}
                  </el-tag>
                  <el-button
                    v-if="canManage"
                    size="small"
                    :type="grant?.granted ? 'danger' : 'primary'"
                    :plain="grant?.granted"
                    :loading="granting"
                    @click="toggleGrant"
                  >
                    {{ grant?.granted ? '撤销授权' : '授权给本租户' }}
                  </el-button>
                </div>
              </div>
            </template>
            <el-descriptions :column="2" size="small">
              <el-descriptions-item label="授权时间">
                {{ formatTime(grant?.granted_at ?? null) }}
              </el-descriptions-item>
              <el-descriptions-item label="授权人">
                <span class="mono">{{ grant?.granted_by ? short(grant.granted_by) : '—' }}</span>
              </el-descriptions-item>
            </el-descriptions>
            <el-alert
              v-if="grant && !grant.granted"
              title="未授权：Agent 无法挂载该 Skill，已有引用在发布前复检时同样会被拒绝。"
              type="info"
              show-icon
              :closable="false"
              class="alert gap-top"
            />
            <p class="page-hint">
              撤销前会展示受影响的已发布环境；撤销后引用该 Skill 的 Agent 版本将无法发布或试调。
            </p>
          </el-card>

          <el-card shadow="never">
            <template #header>
              <div class="card-head">
                <span class="panel-title">引用方</span>
                <span class="muted">{{ references?.items.length ?? 0 }} 个 Agent 版本</span>
              </div>
            </template>
            <div v-if="references?.affected_environments?.length" class="env-row">
              <span class="field-label">当前受影响环境</span>
              <el-tag
                v-for="env in references.affected_environments"
                :key="env"
                size="small"
                type="warning"
              >
                {{ env }}
              </el-tag>
            </div>
            <el-table
              v-if="references?.items.length"
              :data="references.items"
              size="small"
              row-key="agent_version_id"
            >
              <el-table-column label="Agent" min-width="180">
                <template #default="{ row }">
                  <span>{{ row.agent_name }}</span>
                  <span class="muted mono tool-name">{{ row.agent_code }}</span>
                </template>
              </el-table-column>
              <el-table-column label="Agent 版本" width="110">
                <template #default="{ row }">v{{ row.agent_version_no }}</template>
              </el-table-column>
              <el-table-column label="Skill 版本" width="110">
                <template #default="{ row }">{{ versionLabel(row.skill_version_id) }}</template>
              </el-table-column>
              <el-table-column label="发布环境" min-width="150">
                <template #default="{ row }">
                  <template v-if="row.environments.length">
                    <el-tag
                      v-for="env in row.environments"
                      :key="env"
                      size="small"
                      class="env-tag"
                    >
                      {{ env }}
                    </el-tag>
                  </template>
                  <span v-else class="muted">未发布</span>
                </template>
              </el-table-column>
            </el-table>
            <el-empty v-else description="还没有 Agent 版本引用该 Skill。" :image-size="60" />
          </el-card>
        </el-tab-pane>
      </el-tabs>
    </template>
  </div>
</template>

<style scoped>
.breadcrumb {
  margin-bottom: 16px;
}

.title {
  font-size: 18px;
  font-weight: 600;
}

.tag {
  margin-left: 8px;
}

.head-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

.alert {
  margin-bottom: 12px;
}

.summary {
  margin-bottom: 16px;
}

.summary + .alert {
  margin-bottom: 12px;
}

.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.panel-title {
  font-weight: 600;
}

.version-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.note-input {
  width: 180px;
}

.field-block {
  margin-bottom: 16px;
}

.field-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
}

.field-label {
  font-size: 13px;
  font-weight: 600;
  color: #1f2430;
}

.load-mode-select {
  width: 200px;
}

.tool-table {
  margin-bottom: 4px;
}

.tool-select {
  width: 240px;
}

.tool-name {
  margin-left: 6px;
}

.error-text {
  margin-top: 4px;
  font-size: 12px;
  color: #d93025;
}

.hint {
  margin: 12px 0 0;
  font-size: 12px;
  color: #8a93a5;
}

.panel-gap {
  margin-top: 16px;
  border-radius: 10px;
}

.el-card {
  border-radius: 10px;
}

.preview-meta {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
}

.problem-list {
  margin: 4px 0 0;
  padding-left: 18px;
  line-height: 1.6;
}

.preview-text {
  margin: 0;
  padding: 10px 12px;
  border-radius: 6px;
  background: #f7f8fc;
  border: 1px solid #e8eaf0;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 360px;
  overflow: auto;
}

.preview-tools {
  margin-top: 12px;
}

.diff-summary {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
}

.version-select {
  width: 110px;
}

.arrow {
  color: #8b93a5;
}

.diff-block {
  margin-bottom: 14px;
}

.diff-title {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
  font-weight: 600;
  font-size: 13px;
}

.side-label {
  font-size: 12px;
  color: #6b7280;
  margin-bottom: 4px;
}

.side-content {
  margin: 0;
  padding: 8px 10px;
  border-radius: 6px;
  background: #f7f8fc;
  border: 1px solid #e8eaf0;
  font-family: inherit;
  font-size: 12px;
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-word;
  min-height: 32px;
  max-height: 260px;
  overflow: auto;
}

.tag-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 6px;
}

.tag-label {
  width: 40px;
  font-size: 12px;
  color: #6b7280;
}

.change-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
  font-size: 12px;
}

.env-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}

.env-tag {
  margin-right: 4px;
}

.gap-top {
  margin-top: 12px;
}

.muted {
  font-size: 12px;
  color: #9aa3b5;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
</style>
