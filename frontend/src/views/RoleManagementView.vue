<script setup lang="ts">
import { ElMessage, ElMessageBox, type FormInstance, type FormRules } from 'element-plus'
import { computed, onMounted, ref } from 'vue'

import { ApiError, describeError } from '@/api/client'
import {
  createRole,
  deleteRole,
  listPermissions,
  listRoles,
  setRolePermissions,
  updateRole,
  type PermissionItem,
  type Role,
} from '@/api/endpoints'
import { useSessionStore } from '@/stores/session'

const session = useSessionStore()
const canManage = computed(() => session.can('role:manage'))

const roles = ref<Role[]>([])
const permissions = ref<PermissionItem[]>([])
const loading = ref(false)
const error = ref<string | null>(null)
const keyword = ref('')

const ROLE_CODE_PATTERN = /^[a-z0-9][a-z0-9_-]*$/
const RESOURCE_TYPE_LABELS: Record<string, string> = {
  agent: 'Agent',
  prompt: 'Prompt',
  model: '模型',
  tool: '工具',
  skill: 'Skill',
  run: '运行',
  audit: '审计',
  secret: '凭据',
  apikey: 'API Key',
  user: '用户',
  department: '部门',
  role: '角色',
  worker: 'Worker',
  session: '会话',
  insight: '洞察',
}

interface PermissionGroup {
  resourceType: string
  label: string
  items: PermissionItem[]
}

/** 权限点按资源类型分组展示；分组顺序沿用后端清单顺序，组内按编码排序。 */
const permissionGroups = computed<PermissionGroup[]>(() => {
  const groups = new Map<string, PermissionItem[]>()
  for (const item of permissions.value) {
    const list = groups.get(item.resource_type) ?? []
    list.push(item)
    groups.set(item.resource_type, list)
  }
  return [...groups.entries()].map(([resourceType, items]) => ({
    resourceType,
    label: RESOURCE_TYPE_LABELS[resourceType] ?? resourceType,
    items: [...items].sort((a, b) => a.code.localeCompare(b.code)),
  }))
})

const filtered = computed(() => {
  const text = keyword.value.trim().toLowerCase()
  if (!text) return roles.value
  return roles.value.filter((role) => `${role.code} ${role.name}`.toLowerCase().includes(text))
})

async function load(): Promise<void> {
  loading.value = true
  error.value = null
  try {
    const [roleRes, permRes] = await Promise.all([listRoles(), listPermissions()])
    roles.value = roleRes.items
    permissions.value = permRes.items
  } catch (err) {
    error.value = describeError(err)
  } finally {
    loading.value = false
  }
}

// ------------------------------------------------------------------ 新建 / 编辑角色

const dialogVisible = ref(false)
const editVisible = ref(false)
const saving = ref(false)
const dialogError = ref<string | null>(null)
const codeError = ref('')
const formRef = ref<FormInstance>()
const editId = ref('')
const editBuiltin = ref(false)
const form = ref({ code: '', name: '' })

const rules: FormRules = {
  code: [
    { required: true, message: '请输入角色编码', trigger: 'blur' },
    {
      pattern: ROLE_CODE_PATTERN,
      message: '以字母或数字开头，仅允许小写字母、数字、_ 和 -',
      trigger: 'blur',
    },
    { min: 2, max: 64, message: '长度需为 2~64 位', trigger: 'blur' },
  ],
  name: [{ required: true, message: '请输入角色名称', trigger: 'blur' }],
}

function resetDialog(): void {
  dialogError.value = null
  codeError.value = ''
}

function openCreate(): void {
  resetDialog()
  form.value = { code: '', name: '' }
  editVisible.value = false
  dialogVisible.value = true
}

function openEdit(role: Role): void {
  resetDialog()
  editId.value = role.id
  editBuiltin.value = role.builtin
  form.value = { code: role.code, name: role.name }
  dialogVisible.value = false
  editVisible.value = true
}

function handleApiError(err: unknown): void {
  if (err instanceof ApiError) {
    if (err.code === 'CONFLICT') {
      codeError.value = '该角色编码已存在，请换一个'
      return
    }
    if (err.code === 'VALIDATION_FAILED') {
      const detail = err.details.find((item) => item.field === 'code')
      if (detail) {
        codeError.value =
          detail.reason === 'builtin role code cannot be changed'
            ? '内置角色编码不可修改'
            : detail.reason ?? '角色编码不合法'
        return
      }
    }
  }
  dialogError.value = describeError(err)
}

async function submitCreate(): Promise<void> {
  if (!formRef.value || saving.value) return
  resetDialog()
  const valid = await formRef.value.validate().catch(() => false)
  if (!valid) return
  saving.value = true
  try {
    await createRole({
      code: form.value.code.trim(),
      name: form.value.name.trim(),
      permission_codes: [],
    })
    dialogVisible.value = false
    ElMessage.success(`已创建角色 ${form.value.code.trim()}`)
    await load()
  } catch (err) {
    handleApiError(err)
  } finally {
    saving.value = false
  }
}

async function submitEdit(): Promise<void> {
  if (!formRef.value || saving.value) return
  resetDialog()
  const valid = await formRef.value.validate().catch(() => false)
  if (!valid) return
  saving.value = true
  try {
    const body: { code?: string; name: string } = { name: form.value.name.trim() }
    if (!editBuiltin.value && form.value.code.trim() !== currentRoleCode()) {
      body.code = form.value.code.trim()
    }
    await updateRole(editId.value, body)
    editVisible.value = false
    ElMessage.success('已保存角色')
    await load()
  } catch (err) {
    handleApiError(err)
  } finally {
    saving.value = false
  }
}

function currentRoleCode(): string {
  return roles.value.find((role) => role.id === editId.value)?.code ?? ''
}

async function remove(role: Role): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确认删除角色「${role.name}（${role.code}）」？删除后将同时移除所有用户的该角色关联。`,
      '删除角色',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  try {
    await deleteRole(role.id)
    ElMessage.success(`已删除角色 ${role.code}`)
    await load()
  } catch (err) {
    ElMessage.error(describeError(err))
  }
}

// ------------------------------------------------------------------ 权限点勾选矩阵

const permVisible = ref(false)
const permSaving = ref(false)
const permError = ref<string | null>(null)
const permRoleId = ref('')
const permRoleLabel = ref('')
const permRoleBuiltin = ref(false)
const permSelection = ref<string[]>([])

function openPermissions(role: Role): void {
  permRoleId.value = role.id
  permRoleLabel.value = `${role.name}（${role.code}）`
  permRoleBuiltin.value = role.builtin
  permSelection.value = [...role.permissions]
  permError.value = null
  permVisible.value = true
}

function groupCodes(group: PermissionGroup): string[] {
  return group.items.map((item) => item.code)
}

function isGroupChecked(group: PermissionGroup): boolean {
  const codes = groupCodes(group)
  return codes.length > 0 && codes.every((code) => permSelection.value.includes(code))
}

function isGroupIndeterminate(group: PermissionGroup): boolean {
  const codes = groupCodes(group)
  const selected = codes.filter((code) => permSelection.value.includes(code)).length
  return selected > 0 && selected < codes.length
}

function toggleGroup(group: PermissionGroup, checked: boolean): void {
  const codes = groupCodes(group)
  if (checked) {
    permSelection.value = Array.from(new Set([...permSelection.value, ...codes]))
  } else {
    permSelection.value = permSelection.value.filter((code) => !codes.includes(code))
  }
}

async function submitPermissions(): Promise<void> {
  if (permSaving.value) return
  permError.value = null
  permSaving.value = true
  try {
    await setRolePermissions(permRoleId.value, {
      permission_codes: [...permSelection.value],
    })
    permVisible.value = false
    ElMessage.success('已更新角色权限点')
    await load()
  } catch (err) {
    permError.value = describeError(err)
  } finally {
    permSaving.value = false
  }
}

onMounted(load)
</script>

<template>
  <div>
    <div class="page-head">
      <div>
        <h2 class="page-title">角色管理</h2>
        <p class="page-hint">
          角色是权限点的集合，用户可同时拥有多个角色并取权限点并集。内置角色不可删除，编码不可修改。
        </p>
      </div>
      <div class="actions">
        <el-input v-model="keyword" placeholder="按编码 / 名称过滤" clearable class="search" />
        <el-button :loading="loading" @click="load">刷新</el-button>
        <el-button v-if="canManage" type="primary" @click="openCreate">新建角色</el-button>
      </div>
    </div>

    <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" />

    <el-card shadow="never" class="panel">
      <el-table v-loading="loading" :data="filtered" stripe row-key="id">
        <el-table-column label="编码" width="170">
          <template #default="{ row }">
            <span class="code">{{ row.code }}</span>
            <el-tag v-if="row.builtin" size="small" type="info" class="builtin-tag">内置</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="name" label="名称" min-width="150" show-overflow-tooltip />
        <el-table-column label="权限点" min-width="260">
          <template #default="{ row }">
            <template v-if="row.permissions.length">
              <el-tag
                v-for="code in row.permissions.slice(0, 6)"
                :key="code"
                size="small"
                class="perm-tag"
              >
                {{ code }}
              </el-tag>
              <el-tag v-if="row.permissions.length > 6" size="small" type="info" class="perm-tag">
                +{{ row.permissions.length - 6 }}
              </el-tag>
            </template>
            <span v-else class="muted">未分配权限点</span>
          </template>
        </el-table-column>
        <el-table-column label="成员数" width="90">
          <template #default="{ row }">{{ row.member_count }}</template>
        </el-table-column>
        <el-table-column v-if="canManage" label="操作" width="220" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="openPermissions(row)">配置权限</el-button>
            <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
            <el-button link type="danger" :disabled="row.builtin" @click="remove(row)">
              删除
            </el-button>
          </template>
        </el-table-column>
      </el-table>

      <el-empty v-if="!loading && !roles.length" description="还没有任何角色。" />
      <el-empty v-else-if="!loading && !filtered.length" description="没有匹配的角色。" />
    </el-card>

    <el-dialog v-model="dialogVisible" title="新建角色" width="460px">
      <el-alert
        v-if="dialogError"
        :title="dialogError"
        type="error"
        show-icon
        :closable="false"
        class="dialog-error"
      />
      <el-form ref="formRef" :model="form" :rules="rules" label-width="84px">
        <el-form-item label="编码" prop="code" :error="codeError || undefined">
          <el-input
            v-model="form.code"
            placeholder="如 operator"
            maxlength="64"
            @input="codeError = ''"
          />
        </el-form-item>
        <el-form-item label="名称" prop="name">
          <el-input v-model="form.name" placeholder="如 运营人员" maxlength="80" />
        </el-form-item>
      </el-form>
      <p class="dialog-hint">创建后可在「配置权限」中勾选该角色拥有的权限点。</p>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitCreate">创建</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="editVisible" title="编辑角色" width="460px">
      <el-alert
        v-if="dialogError"
        :title="dialogError"
        type="error"
        show-icon
        :closable="false"
        class="dialog-error"
      />
      <el-form ref="formRef" :model="form" :rules="rules" label-width="84px">
        <el-form-item label="编码" prop="code" :error="codeError || undefined">
          <el-input
            v-model="form.code"
            :disabled="editBuiltin"
            maxlength="64"
            @input="codeError = ''"
          />
        </el-form-item>
        <el-form-item label="名称" prop="name">
          <el-input v-model="form.name" maxlength="80" />
        </el-form-item>
      </el-form>
      <p v-if="editBuiltin" class="dialog-hint">内置角色的编码不可修改。</p>
      <template #footer>
        <el-button @click="editVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitEdit">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="permVisible" title="配置权限点" width="640px">
      <p class="dialog-hint">
        为 {{ permRoleLabel }} 勾选权限点。
        <template v-if="permRoleBuiltin">内置 <code>admin</code> 角色默认拥有全部权限点。</template>
      </p>
      <el-alert
        v-if="permError"
        :title="permError"
        type="error"
        show-icon
        :closable="false"
        class="dialog-error"
      />
      <el-checkbox-group v-model="permSelection" class="perm-groups">
        <div v-for="group in permissionGroups" :key="group.resourceType" class="perm-group">
          <el-checkbox
            :model-value="isGroupChecked(group)"
            :indeterminate="isGroupIndeterminate(group)"
            class="group-title"
            @change="(checked: string | number | boolean) => toggleGroup(group, Boolean(checked))"
          >
            {{ group.label }}
          </el-checkbox>
          <div class="group-items">
            <el-checkbox v-for="item in group.items" :key="item.code" :value="item.code">
              {{ item.name }}
              <span class="muted code-muted">{{ item.code }}</span>
            </el-checkbox>
          </div>
        </div>
      </el-checkbox-group>
      <template #footer>
        <span class="selected-count">已选 {{ permSelection.length }} / {{ permissions.length }}</span>
        <el-button @click="permVisible = false">取消</el-button>
        <el-button type="primary" :loading="permSaving" @click="submitPermissions">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.page-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 16px;
}

.page-head .page-title {
  margin: 0 0 4px;
}

.actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.search {
  width: 220px;
}

.panel {
  border-radius: 10px;
}

.dialog-error {
  margin-bottom: 12px;
}

.dialog-hint {
  margin: 0 0 12px;
  color: #606266;
  font-size: 13px;
}

.code {
  font-family: 'SFMono-Regular', Consolas, monospace;
  font-size: 12px;
}

.builtin-tag {
  margin-left: 6px;
}

.perm-tag {
  margin: 0 6px 4px 0;
}

.perm-groups {
  display: block;
  max-height: 420px;
  overflow-y: auto;
}

.perm-group {
  padding: 8px 0;
  border-bottom: 1px dashed #ebeef5;
}

.perm-group:last-child {
  border-bottom: none;
}

.group-title {
  font-weight: 600;
}

.group-items {
  display: flex;
  flex-wrap: wrap;
  gap: 0 20px;
  padding-left: 24px;
}

.code-muted {
  margin-left: 4px;
}

.selected-count {
  float: left;
  line-height: 32px;
  color: #606266;
  font-size: 12px;
}

.muted {
  color: #9aa3b5;
  font-size: 12px;
}
</style>
