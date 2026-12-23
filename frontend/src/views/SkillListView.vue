<script setup lang="ts">
import { ElMessage, type FormInstance, type FormRules } from 'element-plus'
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { ApiError, describeError } from '@/api/client'
import { createSkill, listSkills, type RiskLevel, type Skill, type SkillStatus } from '@/api/endpoints'
import { useSessionStore } from '@/stores/session'

const router = useRouter()
const session = useSessionStore()

const skills = ref<Skill[]>([])
const loading = ref(false)
const error = ref<string | null>(null)
const keyword = ref('')

const dialogVisible = ref(false)
const creating = ref(false)
const createError = ref<string | null>(null)
const codeError = ref('')
const formRef = ref<FormInstance>()
const form = ref({ code: '', name: '', description: '' })

const SKILL_CODE_PATTERN = /^[A-Za-z0-9_.-]{1,64}$/

const canManage = computed(() => session.can('skill:manage'))

const filtered = computed(() => {
  const text = keyword.value.trim().toLowerCase()
  if (!text) return skills.value
  return skills.value.filter((skill) =>
    `${skill.code} ${skill.name}`.toLowerCase().includes(text),
  )
})

const rules: FormRules = {
  code: [
    { required: true, message: '请输入编码', trigger: 'blur' },
    {
      pattern: SKILL_CODE_PATTERN,
      message: '1~64 位，仅允许字母、数字与 _ . -',
      trigger: 'blur',
    },
  ],
  name: [{ required: true, message: '请输入名称', trigger: 'blur' }],
  description: [{ required: true, message: '请输入触发描述', trigger: 'blur' }],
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

function riskType(risk: RiskLevel | null): 'success' | 'warning' | 'danger' | 'info' {
  if (risk === 'HIGH') return 'danger'
  if (risk === 'WRITE') return 'warning'
  if (risk === 'READ_ONLY') return 'success'
  return 'info'
}

async function load(): Promise<void> {
  loading.value = true
  error.value = null
  try {
    skills.value = await listSkills()
  } catch (err) {
    error.value = describeError(err)
  } finally {
    loading.value = false
  }
}

function openCreate(): void {
  form.value = { code: '', name: '', description: '' }
  codeError.value = ''
  createError.value = null
  dialogVisible.value = true
}

async function submit(): Promise<void> {
  if (!formRef.value || creating.value) return
  codeError.value = ''
  createError.value = null
  const valid = await formRef.value.validate().catch(() => false)
  if (!valid) return

  creating.value = true
  try {
    const created = await createSkill({
      code: form.value.code.trim(),
      name: form.value.name.trim(),
      description: form.value.description.trim(),
    })
    dialogVisible.value = false
    ElMessage.success(`已创建 Skill ${created.code}`)
    await router.push(`/skills/${created.id}`)
  } catch (err) {
    if (err instanceof ApiError) {
      if (err.code === 'CONFLICT') {
        // 后端编码冲突不带 details，按语义定位到 code 字段，其余输入保持不变。
        codeError.value = '该编码在本租户已存在，请换一个'
        return
      }
      if (err.code === 'VALIDATION_FAILED') {
        const codeDetail = err.details.find((detail) => detail.field === 'code')
        if (codeDetail) {
          codeError.value = codeDetail.reason ?? '编码不合法'
          return
        }
      }
    }
    createError.value = describeError(err)
  } finally {
    creating.value = false
  }
}

onMounted(load)
</script>

<template>
  <div>
    <div class="page-head">
      <div>
        <h2 class="page-title">Skill 管理</h2>
        <p class="page-hint">Skill 以正文与触发描述注入执行上下文，可引用已授权工具并随版本不可变保存。</p>
      </div>
      <div class="actions">
        <el-input
          v-model="keyword"
          placeholder="按编码 / 名称过滤"
          clearable
          class="search"
        />
        <el-button :loading="loading" @click="load">刷新</el-button>
        <el-button v-if="canManage" type="primary" @click="openCreate">新建 Skill</el-button>
      </div>
    </div>

    <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" />

    <el-card shadow="never" class="panel">
      <el-table v-loading="loading" :data="filtered" stripe row-key="id">
        <el-table-column prop="code" label="编码" width="190" />
        <el-table-column prop="name" label="名称" min-width="150" show-overflow-tooltip />
        <el-table-column prop="description" label="触发描述" min-width="240" show-overflow-tooltip />
        <el-table-column label="状态" width="100">
          <template #default="{ row }">
            <el-tag :type="statusType(row.status)" size="small">
              {{ statusLabel(row.status) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="最新版本" width="100">
          <template #default="{ row }">
            {{ row.latest_version_no === null ? '—' : `v${row.latest_version_no}` }}
          </template>
        </el-table-column>
        <el-table-column label="聚合风险" width="110">
          <template #default="{ row }">
            <el-tag v-if="row.risk_level" :type="riskType(row.risk_level)" size="small">
              {{ row.risk_level }}
            </el-tag>
            <span v-else class="muted">—</span>
          </template>
        </el-table-column>
        <el-table-column label="引用数" width="90">
          <template #default="{ row }">{{ row.reference_count }}</template>
        </el-table-column>
        <el-table-column label="操作" width="120" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="router.push(`/skills/${row.id}`)">
              正文与版本
            </el-button>
          </template>
        </el-table-column>
      </el-table>

      <el-empty
        v-if="!loading && !skills.length"
        description="还没有任何 Skill。"
      >
        <el-button v-if="canManage" type="primary" @click="openCreate">新建 Skill</el-button>
      </el-empty>
      <el-empty
        v-else-if="!loading && !filtered.length"
        description="没有匹配的 Skill。"
      />
    </el-card>

    <el-dialog v-model="dialogVisible" title="新建 Skill" width="500px">
      <el-alert
        v-if="createError"
        :title="createError"
        type="error"
        show-icon
        :closable="false"
        class="dialog-error"
      />
      <el-form ref="formRef" :model="form" :rules="rules" label-width="84px">
        <el-form-item label="编码" prop="code" :error="codeError || undefined">
          <el-input
            v-model="form.code"
            placeholder="如 ticket_triage"
            maxlength="64"
            @input="codeError = ''"
          />
        </el-form-item>
        <el-form-item label="名称" prop="name">
          <el-input v-model="form.name" placeholder="如 工单分诊助手" maxlength="160" />
        </el-form-item>
        <el-form-item label="触发描述" prop="description">
          <el-input
            v-model="form.description"
            type="textarea"
            :autosize="{ minRows: 3, maxRows: 5 }"
            placeholder="面向模型的触发描述：说明何时应当使用该 Skill"
          />
        </el-form-item>
      </el-form>
      <p class="page-hint">创建后进入详情页编写正文与选择工具，保存时才会生成 v1。</p>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="creating" @click="submit">创建</el-button>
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

.panel {
  border-radius: 10px;
}

.dialog-error {
  margin-bottom: 12px;
}

.muted {
  color: #9aa3b5;
  font-size: 12px;
}
</style>
