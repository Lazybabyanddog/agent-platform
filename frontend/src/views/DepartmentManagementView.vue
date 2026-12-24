<script setup lang="ts">
import { ElMessage, ElMessageBox, type FormInstance, type FormRules } from 'element-plus'
import { computed, onMounted, ref } from 'vue'

import { ApiError, describeError } from '@/api/client'
import {
  createDepartment,
  deleteDepartment,
  listDepartments,
  updateDepartment,
  type Department,
} from '@/api/endpoints'
import { useSessionStore } from '@/stores/session'

interface DepartmentNode extends Department {
  children: DepartmentNode[]
}

const session = useSessionStore()
const canManage = computed(() => session.can('department:manage'))

const departments = ref<Department[]>([])
const loading = ref(false)
const error = ref<string | null>(null)

function buildTree(items: Department[]): DepartmentNode[] {
  const byId = new Map<string, DepartmentNode>()
  for (const item of items) byId.set(item.id, { ...item, children: [] })
  const roots: DepartmentNode[] = []
  for (const node of byId.values()) {
    const parent = node.parent_id ? byId.get(node.parent_id) : undefined
    if (parent) parent.children.push(node)
    else roots.push(node)
  }
  const sortNodes = (nodes: DepartmentNode[]): void => {
    nodes.sort((a, b) => a.sort - b.sort || a.name.localeCompare(b.name))
    for (const node of nodes) sortNodes(node.children)
  }
  sortNodes(roots)
  return roots
}

const tree = computed(() => buildTree(departments.value))

/** 编辑时禁止把上级设为自身或自身后代，避免成环请求。 */
function descendantIds(id: string): Set<string> {
  const result = new Set<string>()
  const walk = (parentId: string): void => {
    for (const item of departments.value) {
      if (item.parent_id === parentId && !result.has(item.id)) {
        result.add(item.id)
        walk(item.id)
      }
    }
  }
  walk(id)
  return result
}

const parentOptions = computed<Department[]>(() => {
  if (!editVisible.value || !editId.value) return departments.value
  const blocked = descendantIds(editId.value)
  blocked.add(editId.value)
  return departments.value.filter((item) => !blocked.has(item.id))
})

async function load(): Promise<void> {
  loading.value = true
  error.value = null
  try {
    departments.value = (await listDepartments()).items
  } catch (err) {
    error.value = describeError(err)
  } finally {
    loading.value = false
  }
}

// ------------------------------------------------------------------ 新建 / 编辑

const dialogVisible = ref(false)
const editVisible = ref(false)
const saving = ref(false)
const dialogError = ref<string | null>(null)
const nameError = ref('')
const parentError = ref('')
const formRef = ref<FormInstance>()
const editId = ref('')
const form = ref({ name: '', parent_id: '', sort: 0 })

const rules: FormRules = {
  name: [{ required: true, message: '请输入部门名称', trigger: 'blur' }],
}

function resetForm(): void {
  form.value = { name: '', parent_id: '', sort: 0 }
  dialogError.value = null
  nameError.value = ''
  parentError.value = ''
}

function openCreate(parentId?: string): void {
  resetForm()
  form.value.parent_id = parentId ?? ''
  editVisible.value = false
  dialogVisible.value = true
}

function openEdit(department: Department): void {
  resetForm()
  editId.value = department.id
  form.value = {
    name: department.name,
    parent_id: department.parent_id ?? '',
    sort: department.sort,
  }
  dialogVisible.value = false
  editVisible.value = true
}

function handleApiError(err: unknown): void {
  if (err instanceof ApiError) {
    if (err.code === 'CONFLICT') {
      nameError.value = '同级下已存在同名部门，请换一个名称'
      return
    }
    if (err.code === 'VALIDATION_FAILED') {
      const parentDetail = err.details.find((detail) => detail.field === 'parent_id')
      if (parentDetail) {
        parentError.value =
          parentDetail.reason === 'cannot move department under itself or its descendant'
            ? '不能将部门移动到自身或其下级部门下'
            : parentDetail.reason ?? '上级部门不合法'
        return
      }
      const nameDetail = err.details.find((detail) => detail.field === 'name')
      if (nameDetail) {
        nameError.value = nameDetail.reason ?? '部门名称不合法'
        return
      }
    }
  }
  dialogError.value = describeError(err)
}

async function submitCreate(): Promise<void> {
  if (!formRef.value || saving.value) return
  resetForm()
  const valid = await formRef.value.validate().catch(() => false)
  if (!valid) return
  saving.value = true
  try {
    await createDepartment({
      name: form.value.name.trim(),
      parent_id: form.value.parent_id || null,
      sort: form.value.sort,
    })
    dialogVisible.value = false
    ElMessage.success(`已创建部门 ${form.value.name.trim()}`)
    await load()
  } catch (err) {
    handleApiError(err)
  } finally {
    saving.value = false
  }
}

async function submitEdit(): Promise<void> {
  if (!formRef.value || saving.value) return
  resetForm()
  const valid = await formRef.value.validate().catch(() => false)
  if (!valid) return
  saving.value = true
  try {
    await updateDepartment(editId.value, {
      name: form.value.name.trim(),
      parent_id: form.value.parent_id || null,
      sort: form.value.sort,
    })
    editVisible.value = false
    ElMessage.success('已保存部门')
    await load()
  } catch (err) {
    handleApiError(err)
  } finally {
    saving.value = false
  }
}

async function remove(department: Department): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确认删除部门「${department.name}」？存在子部门或成员时无法删除。`,
      '删除部门',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  try {
    await deleteDepartment(department.id)
    ElMessage.success(`已删除部门 ${department.name}`)
    await load()
  } catch (err) {
    ElMessage.error(describeError(err))
  }
}

onMounted(load)
</script>

<template>
  <div>
    <div class="page-head">
      <div>
        <h2 class="page-title">部门管理</h2>
        <p class="page-hint">
          部门以树形维护组织归属，用于用户分组与筛选；不限制业务数据可见范围。
        </p>
      </div>
      <div class="actions">
        <el-button :loading="loading" @click="load">刷新</el-button>
        <el-button v-if="canManage" type="primary" @click="openCreate()">新建部门</el-button>
      </div>
    </div>

    <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" />

    <el-card shadow="never" class="panel">
      <el-table
        v-loading="loading"
        :data="tree"
        row-key="id"
        default-expand-all
        :tree-props="{ children: 'children' }"
      >
        <el-table-column prop="name" label="部门名称" min-width="220" />
        <el-table-column prop="sort" label="排序" width="90" />
        <el-table-column v-if="canManage" label="操作" width="240" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="openCreate(row.id)">新建子部门</el-button>
            <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
            <el-button link type="danger" @click="remove(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>

      <el-empty v-if="!loading && !departments.length" description="还没有任何部门。">
        <el-button v-if="canManage" type="primary" @click="openCreate()">新建部门</el-button>
      </el-empty>
    </el-card>

    <el-dialog v-model="dialogVisible" title="新建部门" width="460px">
      <el-alert
        v-if="dialogError"
        :title="dialogError"
        type="error"
        show-icon
        :closable="false"
        class="dialog-error"
      />
      <el-form ref="formRef" :model="form" :rules="rules" label-width="88px">
        <el-form-item label="部门名称" prop="name" :error="nameError || undefined">
          <el-input v-model="form.name" placeholder="如 研发部" maxlength="80" @input="nameError = ''" />
        </el-form-item>
        <el-form-item label="上级部门" prop="parent_id" :error="parentError || undefined">
          <el-select
            v-model="form.parent_id"
            placeholder="不选则为顶级部门"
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
        <el-form-item label="排序" prop="sort">
          <el-input-number v-model="form.sort" :min="0" :max="9999" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitCreate">创建</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="editVisible" title="编辑部门" width="460px">
      <el-alert
        v-if="dialogError"
        :title="dialogError"
        type="error"
        show-icon
        :closable="false"
        class="dialog-error"
      />
      <el-form ref="formRef" :model="form" :rules="rules" label-width="88px">
        <el-form-item label="部门名称" prop="name" :error="nameError || undefined">
          <el-input v-model="form.name" maxlength="80" @input="nameError = ''" />
        </el-form-item>
        <el-form-item label="上级部门" prop="parent_id" :error="parentError || undefined">
          <el-select
            v-model="form.parent_id"
            placeholder="不选则为顶级部门"
            clearable
            class="full"
          >
            <el-option
              v-for="item in parentOptions"
              :key="item.id"
              :label="item.name"
              :value="item.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="排序" prop="sort">
          <el-input-number v-model="form.sort" :min="0" :max="9999" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitEdit">保存</el-button>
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

.panel {
  border-radius: 10px;
}

.dialog-error {
  margin-bottom: 12px;
}

.full {
  width: 100%;
}
</style>
