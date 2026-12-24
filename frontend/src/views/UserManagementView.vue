<script setup lang="ts">
import { ElMessage, ElMessageBox, type FormInstance, type FormRules } from 'element-plus'
import { computed, onMounted, ref, watch } from 'vue'

import { ApiError, describeError } from '@/api/client'
import {
  createUser,
  listDepartments,
  listRoles,
  listUsers,
  resetUserPassword,
  setUserRoles,
  updateUser,
  type Department,
  type Role,
  type User,
  type UserStatus,
} from '@/api/endpoints'
import { useSessionStore } from '@/stores/session'

const session = useSessionStore()

const users = ref<User[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(20)
const departments = ref<Department[]>([])
const roles = ref<Role[]>([])
const loading = ref(false)
const error = ref<string | null>(null)
const keyword = ref('')
const departmentFilter = ref('')

const departmentNames = computed(() => {
  const map = new Map<string, string>()
  for (const item of departments.value) map.set(item.id, item.name)
  return map
})

const filtered = computed(() => {
  const text = keyword.value.trim().toLowerCase()
  if (!text) return users.value
  return users.value.filter((user) =>
    `${user.email} ${user.display_name} ${user.roles.map((r) => r.code).join(' ')}`
      .toLowerCase()
      .includes(text),
  )
})

const canManage = computed(() => session.can('user:manage'))
const isSelf = (user: User): boolean => user.id === session.actorId

async function load(): Promise<void> {
  loading.value = true
  error.value = null
  try {
    const res = await listUsers({
      page: page.value,
      page_size: pageSize.value,
      department_id: departmentFilter.value || undefined,
    })
    users.value = res.items
    total.value = res.total
  } catch (err) {
    error.value = describeError(err)
  } finally {
    loading.value = false
  }
}

async function loadRefs(): Promise<void> {
  try {
    const [deptRes, roleRes] = await Promise.all([listDepartments(), listRoles()])
    departments.value = deptRes.items
    roles.value = roleRes.items
  } catch {
    // 引用数据加载失败不覆盖主列表错误，页面仍可展示已加载的用户
  }
}

function search(): void {
  page.value = 1
  void load()
}

watch(departmentFilter, () => search())

function statusLabel(status: UserStatus): string {
  return status === 'ACTIVE' ? '启用' : '禁用'
}

function formatTime(value: string): string {
  return new Date(value).toLocaleString()
}

// ------------------------------------------------------------------ 创建用户

const createVisible = ref(false)
const creating = ref(false)
const createError = ref<string | null>(null)
const createRef = ref<FormInstance>()
const createForm = ref({
  email: '',
  password: '',
  display_name: '',
  department_id: '',
  role_codes: ['member'] as string[],
})

const createRules: FormRules = {
  email: [
    { required: true, message: '请输入邮箱', trigger: 'blur' },
    { type: 'email', message: '邮箱格式不正确', trigger: 'blur' },
  ],
  password: [
    { required: true, message: '请输入初始密码', trigger: 'blur' },
    { min: 8, max: 128, message: '密码长度需为 8~128 位', trigger: 'blur' },
  ],
  display_name: [{ required: true, message: '请输入显示名', trigger: 'blur' }],
}

function openCreate(): void {
  createForm.value = {
    email: '',
    password: '',
    display_name: '',
    department_id: departmentFilter.value || '',
    role_codes: ['member'],
  }
  createError.value = null
  createVisible.value = true
}

async function submitCreate(): Promise<void> {
  if (!createRef.value || creating.value) return
  createError.value = null
  const valid = await createRef.value.validate().catch(() => false)
  if (!valid) return
  creating.value = true
  try {
    const created = await createUser({
      email: createForm.value.email.trim(),
      password: createForm.value.password,
      display_name: createForm.value.display_name.trim(),
      department_id: createForm.value.department_id || null,
      role_codes: createForm.value.role_codes.length ? createForm.value.role_codes : null,
    })
    createVisible.value = false
    ElMessage.success(`已创建用户 ${created.email}`)
    await load()
  } catch (err) {
    createError.value = describeError(err)
  } finally {
    creating.value = false
  }
}

// ------------------------------------------------------------------ 编辑用户

const editVisible = ref(false)
const saving = ref(false)
const editError = ref<string | null>(null)
const editRef = ref<FormInstance>()
const editId = ref('')
const editForm = ref({ display_name: '', department_id: '' })

const editRules: FormRules = {
  display_name: [{ required: true, message: '请输入显示名', trigger: 'blur' }],
}

function openEdit(user: User): void {
  editId.value = user.id
  editForm.value = {
    display_name: user.display_name,
    department_id: user.department_id ?? '',
  }
  editError.value = null
  editVisible.value = true
}

async function submitEdit(): Promise<void> {
  if (!editRef.value || saving.value) return
  editError.value = null
  const valid = await editRef.value.validate().catch(() => false)
  if (!valid) return
  saving.value = true
  try {
    await updateUser(editId.value, {
      display_name: editForm.value.display_name.trim(),
      department_id: editForm.value.department_id || null,
    })
    editVisible.value = false
    ElMessage.success('已保存用户信息')
    await load()
  } catch (err) {
    editError.value = describeError(err)
  } finally {
    saving.value = false
  }
}

// ------------------------------------------------------------------ 分配角色

const roleVisible = ref(false)
const savingRoles = ref(false)
const roleError = ref<string | null>(null)
const roleUserId = ref('')
const roleUserLabel = ref('')
const roleSelection = ref<string[]>([])

function openRoles(user: User): void {
  roleUserId.value = user.id
  roleUserLabel.value = `${user.display_name}（${user.email}）`
  roleSelection.value = user.roles.map((r) => r.id)
  roleError.value = null
  roleVisible.value = true
}

async function submitRoles(): Promise<void> {
  if (savingRoles.value) return
  roleError.value = null
  savingRoles.value = true
  try {
    await setUserRoles(roleUserId.value, { role_ids: roleSelection.value })
    roleVisible.value = false
    ElMessage.success('已更新用户角色')
    await load()
  } catch (err) {
    roleError.value = describeError(err)
  } finally {
    savingRoles.value = false
  }
}

// ------------------------------------------------------------------ 禁用 / 启用

async function toggleStatus(user: User): Promise<void> {
  const next: UserStatus = user.status === 'ACTIVE' ? 'DISABLED' : 'ACTIVE'
  const verb = next === 'DISABLED' ? '禁用' : '启用'
  try {
    await ElMessageBox.confirm(
      next === 'DISABLED'
        ? `禁用后 ${user.email} 将无法登录，既有令牌立即失效。确认禁用？`
        : `确认启用 ${user.email}？`,
      `${verb}用户`,
      { type: 'warning', confirmButtonText: verb, cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  try {
    await updateUser(user.id, { status: next })
    ElMessage.success(`已${verb}用户 ${user.email}`)
    await load()
  } catch (err) {
    ElMessage.error(describeError(err))
  }
}

// ------------------------------------------------------------------ 重置密码

const passwordVisible = ref(false)
const savingPassword = ref(false)
const passwordError = ref<string | null>(null)
const passwordRef = ref<FormInstance>()
const passwordUserId = ref('')
const passwordUserLabel = ref('')
const passwordForm = ref({ password: '' })

const passwordRules: FormRules = {
  password: [
    { required: true, message: '请输入新密码', trigger: 'blur' },
    { min: 8, max: 128, message: '密码长度需为 8~128 位', trigger: 'blur' },
  ],
}

function openPassword(user: User): void {
  passwordUserId.value = user.id
  passwordUserLabel.value = `${user.display_name}（${user.email}）`
  passwordForm.value = { password: '' }
  passwordError.value = null
  passwordVisible.value = true
}

async function submitPassword(): Promise<void> {
  if (!passwordRef.value || savingPassword.value) return
  passwordError.value = null
  const valid = await passwordRef.value.validate().catch(() => false)
  if (!valid) return
  savingPassword.value = true
  try {
    await resetUserPassword(passwordUserId.value, { password: passwordForm.value.password })
    passwordVisible.value = false
    ElMessage.success('已重置密码')
  } catch (err) {
    if (err instanceof ApiError && err.code === 'VALIDATION_FAILED') {
      const detail = err.details.find((item) => item.field === 'password')
      passwordError.value = detail?.reason ?? describeError(err)
      return
    }
    passwordError.value = describeError(err)
  } finally {
    savingPassword.value = false
  }
}

function onPageChange(value: number): void {
  page.value = value
  void load()
}

function onPageSizeChange(value: number): void {
  pageSize.value = value
  page.value = 1
  void load()
}

onMounted(() => {
  void loadRefs()
  void load()
})
</script>

<template>
  <div>
    <div class="page-head">
      <div>
        <h2 class="page-title">用户管理</h2>
        <p class="page-hint">
          用户归属部门仅用于组织划分；接口可见性只由所分配角色的权限点并集决定。
        </p>
      </div>
      <div class="actions">
        <el-select
          v-model="departmentFilter"
          placeholder="全部部门"
          clearable
          class="dept-filter"
        >
          <el-option
            v-for="item in departments"
            :key="item.id"
            :label="item.name"
            :value="item.id"
          />
        </el-select>
        <el-input
          v-model="keyword"
          placeholder="按邮箱 / 显示名 / 角色过滤"
          clearable
          class="search"
        />
        <el-button :loading="loading" @click="load">刷新</el-button>
        <el-button v-if="canManage" type="primary" @click="openCreate">新建用户</el-button>
      </div>
    </div>

    <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" />

    <el-card shadow="never" class="panel">
      <el-table v-loading="loading" :data="filtered" stripe row-key="id">
        <el-table-column prop="email" label="邮箱" min-width="200" show-overflow-tooltip />
        <el-table-column prop="display_name" label="显示名" min-width="140" show-overflow-tooltip />
        <el-table-column label="部门" min-width="140" show-overflow-tooltip>
          <template #default="{ row }">
            <span v-if="row.department_id">
              {{ departmentNames.get(row.department_id) ?? '未知部门' }}
            </span>
            <span v-else class="muted">未分配</span>
          </template>
        </el-table-column>
        <el-table-column label="角色" min-width="200">
          <template #default="{ row }">
            <el-tag
              v-for="role in row.roles"
              :key="role.id"
              size="small"
              class="role-tag"
            >
              {{ role.name }}（{{ role.code }}）
            </el-tag>
            <span v-if="!row.roles.length" class="muted">无角色</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag :type="row.status === 'ACTIVE' ? 'success' : 'info'" size="small">
              {{ statusLabel(row.status) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="创建时间" width="180">
          <template #default="{ row }">
            <span class="time">{{ formatTime(row.created_at) }}</span>
          </template>
        </el-table-column>
        <el-table-column v-if="canManage" label="操作" width="250" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
            <el-button link type="primary" @click="openRoles(row)">分配角色</el-button>
            <el-button link type="primary" @click="openPassword(row)">重置密码</el-button>
            <el-button
              link
              :type="row.status === 'ACTIVE' ? 'danger' : 'success'"
              :disabled="isSelf(row)"
              :title="isSelf(row) ? '不能禁用当前登录账号' : undefined"
              @click="toggleStatus(row)"
            >
              {{ row.status === 'ACTIVE' ? '禁用' : '启用' }}
            </el-button>
          </template>
        </el-table-column>
      </el-table>

      <div class="pager">
        <el-pagination
          :current-page="page"
          :page-size="pageSize"
          :total="total"
          :page-sizes="[10, 20, 50, 100]"
          layout="total, sizes, prev, pager, next"
          @current-change="onPageChange"
          @size-change="onPageSizeChange"
        />
      </div>

      <el-empty v-if="!loading && !users.length" description="还没有任何用户。" />
      <el-empty v-else-if="!loading && !filtered.length" description="没有匹配的用户。" />
    </el-card>

    <el-dialog v-model="createVisible" title="新建用户" width="520px">
      <el-alert
        v-if="createError"
        :title="createError"
        type="error"
        show-icon
        :closable="false"
        class="dialog-error"
      />
      <el-form ref="createRef" :model="createForm" :rules="createRules" label-width="88px">
        <el-form-item label="邮箱" prop="email">
          <el-input v-model="createForm.email" placeholder="如 alice@example.com" maxlength="160" />
        </el-form-item>
        <el-form-item label="显示名" prop="display_name">
          <el-input v-model="createForm.display_name" placeholder="如 张三" maxlength="80" />
        </el-form-item>
        <el-form-item label="初始密码" prop="password">
          <el-input
            v-model="createForm.password"
            type="password"
            show-password
            placeholder="8~128 位"
            maxlength="128"
          />
        </el-form-item>
        <el-form-item label="部门" prop="department_id">
          <el-select
            v-model="createForm.department_id"
            placeholder="可不选"
            clearable
            class="full"
          >
            <el-option
              v-for="item in departments"
              :key="item.id"
              :label="item.name"
              :value="item.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="角色" prop="role_codes">
          <el-select
            v-model="createForm.role_codes"
            multiple
            placeholder="默认 member"
            class="full"
          >
            <el-option
              v-for="role in roles"
              :key="role.id"
              :label="`${role.name}（${role.code}）`"
              :value="role.code"
            />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" :loading="creating" @click="submitCreate">创建</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="editVisible" title="编辑用户" width="460px">
      <el-alert
        v-if="editError"
        :title="editError"
        type="error"
        show-icon
        :closable="false"
        class="dialog-error"
      />
      <el-form ref="editRef" :model="editForm" :rules="editRules" label-width="88px">
        <el-form-item label="显示名" prop="display_name">
          <el-input v-model="editForm.display_name" maxlength="80" />
        </el-form-item>
        <el-form-item label="部门" prop="department_id">
          <el-select
            v-model="editForm.department_id"
            placeholder="可不选"
            clearable
            class="full"
          >
            <el-option
              v-for="item in departments"
              :key="item.id"
              :label="item.name"
              :value="item.id"
            />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitEdit">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="roleVisible" title="分配角色" width="460px">
      <p class="dialog-hint">为 {{ roleUserLabel }} 选择角色，最终权限取所选角色权限点的并集。</p>
      <el-alert
        v-if="roleError"
        :title="roleError"
        type="error"
        show-icon
        :closable="false"
        class="dialog-error"
      />
      <el-checkbox-group v-model="roleSelection" class="role-list">
        <el-checkbox
          v-for="role in roles"
          :key="role.id"
          :value="role.id"
          class="role-option"
        >
          {{ role.name }}（{{ role.code }}）
          <span class="muted">· {{ role.permissions.length }} 个权限点</span>
        </el-checkbox>
      </el-checkbox-group>
      <template #footer>
        <el-button @click="roleVisible = false">取消</el-button>
        <el-button type="primary" :loading="savingRoles" @click="submitRoles">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="passwordVisible" title="重置密码" width="440px">
      <p class="dialog-hint">重置 {{ passwordUserLabel }} 的登录密码。</p>
      <el-alert
        v-if="passwordError"
        :title="passwordError"
        type="error"
        show-icon
        :closable="false"
        class="dialog-error"
      />
      <el-form ref="passwordRef" :model="passwordForm" :rules="passwordRules" label-width="88px">
        <el-form-item label="新密码" prop="password">
          <el-input
            v-model="passwordForm.password"
            type="password"
            show-password
            placeholder="8~128 位"
            maxlength="128"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="passwordVisible = false">取消</el-button>
        <el-button type="primary" :loading="savingPassword" @click="submitPassword">
          重置
        </el-button>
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
  width: 240px;
}

.dept-filter {
  width: 180px;
}

.panel {
  border-radius: 10px;
}

.pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 12px;
}

.dialog-error {
  margin-bottom: 12px;
}

.dialog-hint {
  margin: 0 0 12px;
  color: #606266;
  font-size: 13px;
}

.role-tag {
  margin: 0 6px 4px 0;
}

.role-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.role-option {
  height: auto;
  margin-right: 0;
}

.full {
  width: 100%;
}

.time {
  color: #606266;
  font-size: 12px;
}

.muted {
  color: #9aa3b5;
  font-size: 12px;
}
</style>
