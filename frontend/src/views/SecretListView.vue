<script setup lang="ts">
import { ElMessage, ElMessageBox, type FormInstance, type FormRules } from 'element-plus'
import { computed, onMounted, ref, watch } from 'vue'

import { describeError } from '@/api/client'
import {
  createSecret,
  disableSecret,
  getSecretUsages,
  listSecrets,
  rotateSecret,
  type Secret,
  type SecretCategory,
  type SecretUsage,
} from '@/api/endpoints'
import NoticeBanner from '@/components/common/NoticeBanner.vue'
import { useSessionStore } from '@/stores/session'

const session = useSessionStore()
const canManage = computed(() => session.can('secret:manage'))

const secrets = ref<Secret[]>([])
const loading = ref(false)
const error = ref<string | null>(null)
const keyword = ref('')
/** 分类筛选走服务端：凭据用途决定它能被哪类配置引用，列表口径需要一致。 */
const categoryFilter = ref<SecretCategory | null>(null)

const filtered = computed(() => {
  const text = keyword.value.trim().toLowerCase()
  if (!text) return secrets.value
  return secrets.value.filter((item) => item.name.toLowerCase().includes(text))
})

function formatTime(value: string): string {
  return new Date(value).toLocaleString()
}

function statusType(status: string): 'success' | 'info' {
  return status === 'ACTIVE' ? 'success' : 'info'
}

async function load(): Promise<void> {
  loading.value = true
  error.value = null
  try {
    secrets.value = (await listSecrets(categoryFilter.value)).items
  } catch (err) {
    error.value = describeError(err)
  } finally {
    loading.value = false
  }
}

// ---------------------------------------------------------------- 新建（唯一键冲突只提示，不静默轮换）

const createVisible = ref(false)
const createSubmitting = ref(false)
const createError = ref<string | null>(null)
const createFormRef = ref<FormInstance>()
const createForm = ref<{ code: string; name: string; category: SecretCategory; value: string }>({
  code: '',
  name: '',
  category: 'llm',
  value: '',
})

/** 用途决定凭据能出现在哪类配置的下拉里：模型供应商只认 llm，工具与 MCP 只认 mcp。 */
const SECRET_CATEGORIES: Array<{ value: SecretCategory; label: string; hint: string }> = [
  { value: 'llm', label: '模型供应商', hint: '如 OpenAI、Anthropic 的 API Key' },
  { value: 'mcp', label: '工具 / MCP', hint: '远程 MCP 工具鉴权用的 Token' },
]

function categoryLabel(category: SecretCategory | null | undefined): string {
  if (!category) return '未分类'
  return SECRET_CATEGORIES.find((item) => item.value === category)?.label ?? category
}

watch(categoryFilter, () => {
  void load()
})

/**
 * `code` 与 `name` 都是唯一键，重复时服务端返回 409；轮换必须显式发起，不在新建里静默升级版本。
 * 这里提前判定，把「该去轮换」的结论直接告诉用户，而不是让他保存后再读一条冲突错误。
 */
const codeConflict = computed(() => {
  const code = createForm.value.code.trim()
  if (!code) return undefined
  return secrets.value.find((item) => item.code === code)
})

const nameConflict = computed(() => {
  const name = createForm.value.name.trim()
  if (!name) return undefined
  return secrets.value.find((item) => item.name === name)
})

/** 优先报标识冲突：标识是引用入口，比展示名更值得先改。 */
const conflict = computed(() => codeConflict.value ?? nameConflict.value ?? null)

const conflictField = computed(() => (codeConflict.value ? '标识' : '名称'))

const conflictHint = computed(() => {
  const hit = conflict.value
  if (!hit) return ''
  return `${conflictField.value}「${conflictField.value === '标识' ? hit.code : hit.name}」已被凭据「${hit.name}」占用（v${hit.key_version}）。如需更新密钥，请关闭本窗口，在列表中对它点击「轮换」：引用 ID 不变，内容与版本号更新。`
})

/** 冲突时一键转去轮换：不再让用户手动关窗再找行。 */
function goRotate(): void {
  const hit = conflict.value
  if (!hit) return
  createVisible.value = false
  openRotate(hit)
}

const createRules: FormRules = {
  code: [
    { required: true, message: '请输入凭据标识', trigger: 'blur' },
    {
      pattern: /^[A-Za-z0-9_.-]{1,64}$/,
      message: '1~64 位，仅允许字母、数字与 _ . -',
      trigger: 'blur',
    },
  ],
  name: [
    { required: true, message: '请输入凭据名称', trigger: 'blur' },
    {
      pattern: /^[A-Za-z0-9_.-]{1,120}$/,
      message: '1~120 位，仅允许字母、数字与 _ . -',
      trigger: 'blur',
    },
  ],
  category: [{ required: true, message: '请选择凭据用途', trigger: 'change' }],
  value: [{ required: true, message: '请输入凭据内容', trigger: 'blur' }],
}

function openCreate(): void {
  createForm.value = { code: '', name: '', category: 'llm', value: '' }
  createError.value = null
  createVisible.value = true
}

async function submitCreate(): Promise<void> {
  if (!createFormRef.value) return
  createError.value = null
  const valid = await createFormRef.value.validate().catch(() => false)
  if (!valid) return

  if (!createForm.value.value) {
    createError.value = '凭据内容不能为空'
    return
  }

  // 唯一键冲突不做静默轮换：保存按钮已禁用，这里兜住回车提交
  if (conflict.value) {
    createError.value = conflictHint.value
    return
  }

  createSubmitting.value = true
  try {
    const saved = await createSecret({
      code: createForm.value.code.trim(),
      name: createForm.value.name.trim(),
      category: createForm.value.category,
      // 密钥原样提交，不 trim：前后空白可能是有意义的部分
      value: createForm.value.value,
    })
    createVisible.value = false
    ElMessage.success(`凭据 ${saved.name} 已保存（v${saved.key_version}）`)
    await load()
  } catch (err) {
    createError.value = describeError(err)
  } finally {
    createSubmitting.value = false
  }
}

// ---------------------------------------------------------------- 轮换

const rotateVisible = ref(false)
const rotateSubmitting = ref(false)
const rotateError = ref<string | null>(null)
const rotateTarget = ref<Secret | null>(null)
const rotateFormRef = ref<FormInstance>()
const rotateForm = ref({ value: '' })

const rotateRules: FormRules = {
  value: [{ required: true, message: '请输入新的凭据内容', trigger: 'blur' }],
}

function openRotate(row: Secret): void {
  rotateTarget.value = row
  rotateForm.value = { value: '' }
  rotateError.value = null
  rotateVisible.value = true
}

async function submitRotate(): Promise<void> {
  if (!rotateFormRef.value || !rotateTarget.value) return
  rotateError.value = null
  const valid = await rotateFormRef.value.validate().catch(() => false)
  if (!valid) return

  rotateSubmitting.value = true
  try {
    const saved = await rotateSecret(rotateTarget.value.id, { value: rotateForm.value.value })
    rotateVisible.value = false
    ElMessage.success(`凭据 ${saved.name} 已轮换到 v${saved.key_version}`)
    await load()
  } catch (err) {
    rotateError.value = describeError(err)
  } finally {
    rotateSubmitting.value = false
  }
}

// ---------------------------------------------------------------- 引用反查

const usageVisible = ref(false)
const usageLoading = ref(false)
const usageError = ref<string | null>(null)
const usage = ref<SecretUsage | null>(null)
const usageTarget = ref<Secret | null>(null)

async function openUsages(row: Secret): Promise<void> {
  usageTarget.value = row
  usage.value = null
  usageError.value = null
  usageVisible.value = true
  usageLoading.value = true
  try {
    usage.value = await getSecretUsages(row.code)
  } catch (err) {
    usageError.value = describeError(err)
  } finally {
    usageLoading.value = false
  }
}

// ---------------------------------------------------------------- 停用

const disablingId = ref<string | null>(null)

/** 反查失败不阻塞停用，把影响面降级为「数量未知」而不是假装 0 引用。 */
async function usageTotal(row: Secret): Promise<number | null> {
  try {
    return (await getSecretUsages(row.code)).total
  } catch {
    return null
  }
}

async function disable(row: Secret): Promise<void> {
  const total = await usageTotal(row)
  const impact =
    total === null
      ? '引用数量未知（反查失败）'
      : total === 0
        ? '当前没有引用方'
        : `当前有 ${total} 处引用，停用后这些调用会因凭据不可用而失败`
  const confirmed = await ElMessageBox.confirm(
    `停用「${row.name}」：${impact}；引用配置不会自动切换。凭据记录会保留，可通过轮换重新启用。`,
    '确认停用凭据',
    { confirmButtonText: '停用', cancelButtonText: '取消', type: 'warning' },
  ).catch(() => false)
  if (!confirmed) return

  disablingId.value = row.id
  try {
    await disableSecret(row.id)
    ElMessage.success(`凭据 ${row.name} 已停用`)
    await load()
  } catch (err) {
    error.value = describeError(err)
  } finally {
    disablingId.value = null
  }
}

onMounted(load)
</script>

<template>
  <div>
    <div class="page-head">
      <div>
        <h2 class="page-title">凭据管理</h2>
        <p class="page-hint">
          存放模型供应商与远程 MCP 工具使用的密钥。内容加密入库，接口与界面只回显掩码。
        </p>
      </div>
      <div class="actions">
        <el-input v-model="keyword" placeholder="按名称过滤" clearable class="search" />
        <el-select
          v-model="categoryFilter"
          clearable
          placeholder="全部用途"
          class="category-filter"
        >
          <el-option
            v-for="item in SECRET_CATEGORIES"
            :key="item.value"
            :label="item.label"
            :value="item.value"
          />
        </el-select>
        <el-button :loading="loading" @click="load">刷新</el-button>
        <el-button v-if="canManage" type="primary" @click="openCreate">新建凭据</el-button>
      </div>
    </div>

    <NoticeBanner
      tone="info"
      title="凭据只暴露引用，不回显内容"
      description="内容以 AES-GCM 加密存储，界面只展示掩码与版本号。标识与名称均唯一，更新密钥请使用「轮换」，引用 ID 不变。"
    />

    <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" class="alert">
      <template #default>
        <el-button size="small" @click="load">重试</el-button>
      </template>
    </el-alert>

    <el-table v-loading="loading" :data="filtered" stripe row-key="id">
      <el-table-column label="名称" min-width="160">
        <template #default="{ row }">
          <div>{{ row.name }}</div>
          <div class="masked code-line">{{ row.code }}</div>
        </template>
      </el-table-column>
      <el-table-column label="用途" width="120">
        <template #default="{ row }">
          <el-tag size="small" effect="plain">{{ categoryLabel(row.category) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="内容" width="120">
        <template #default="{ row }">
          <span class="masked">{{ row.masked }}</span>
        </template>
      </el-table-column>
      <el-table-column label="状态" width="100">
        <template #default="{ row }">
          <el-tag :type="statusType(row.status)" size="small">
            {{ row.status === 'ACTIVE' ? '启用中' : '已停用' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="版本" width="80">
        <template #default="{ row }">v{{ row.key_version }}</template>
      </el-table-column>
      <el-table-column label="创建时间" width="180">
        <template #default="{ row }">{{ formatTime(row.created_at) }}</template>
      </el-table-column>
      <el-table-column label="操作" width="190" fixed="right">
        <template #default="{ row }">
          <el-button link @click="openUsages(row)">引用</el-button>
          <template v-if="canManage">
            <el-button link type="primary" @click="openRotate(row)">轮换</el-button>
            <el-button
              link
              type="danger"
              :disabled="row.status !== 'ACTIVE'"
              :loading="disablingId === row.id"
              @click="disable(row)"
            >
              停用
            </el-button>
          </template>
          <span v-else class="muted">只读</span>
        </template>
      </el-table-column>
    </el-table>

    <el-empty
      v-if="!loading && !filtered.length"
      :description="
        secrets.length
          ? '没有匹配的凭据。'
          : categoryFilter
            ? '该用途下还没有凭据。'
            : '还没有创建任何凭据。'
      "
    >
      <el-button v-if="canManage && !secrets.length" type="primary" @click="openCreate">
        新建凭据
      </el-button>
    </el-empty>

    <el-dialog v-model="createVisible" title="新建凭据" width="520px" destroy-on-close>
      <el-alert
        v-if="createError"
        :title="createError"
        type="error"
        show-icon
        :closable="false"
        class="dialog-error"
      />
      <NoticeBanner
        v-if="conflict"
        tone="warning"
        title="该凭据已存在，不能重复新建"
        :description="conflictHint"
      >
        <el-button size="small" type="warning" plain class="banner-action" @click="goRotate">
          去轮换
        </el-button>
      </NoticeBanner>
      <el-form ref="createFormRef" :model="createForm" :rules="createRules" label-width="88px">
        <el-form-item label="标识" prop="code">
          <el-input v-model="createForm.code" maxlength="64" placeholder="如 openai_main" />
        </el-form-item>
        <el-form-item label="名称" prop="name">
          <el-input v-model="createForm.name" maxlength="120" placeholder="如 openai-main" />
        </el-form-item>
        <el-form-item label="用途" prop="category">
          <el-select v-model="createForm.category" placeholder="选择凭据用途" class="category-select">
            <el-option
              v-for="item in SECRET_CATEGORIES"
              :key="item.value"
              :label="item.label"
              :value="item.value"
            >
              <span>{{ item.label }}</span>
              <span class="option-hint">{{ item.hint }}</span>
            </el-option>
          </el-select>
        </el-form-item>
        <el-form-item label="凭据内容" prop="value">
          <el-input
            v-model="createForm.value"
            type="password"
            show-password
            autocomplete="new-password"
            placeholder="粘贴 API Key，保存后不可回显"
          />
        </el-form-item>
      </el-form>
      <p class="page-hint dialog-hint">
        标识与名称只允许字母、数字与 _ . -；标识用于引用与去重，用途决定它出现在模型供应商还是工具的下拉中。
      </p>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button
          type="primary"
          :loading="createSubmitting"
          :disabled="Boolean(conflict)"
          @click="submitCreate"
        >
          保存
        </el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="rotateVisible" title="轮换凭据" width="520px" destroy-on-close>
      <el-alert
        v-if="rotateError"
        :title="rotateError"
        type="error"
        show-icon
        :closable="false"
        class="dialog-error"
      />
      <NoticeBanner
        tone="warning"
        title="轮换会立即影响所有引用方"
        :description="`「${rotateTarget?.name ?? ''}」当前为 v${
          rotateTarget?.key_version ?? 0
        }，保存后升到 v${
          (rotateTarget?.key_version ?? 0) + 1
        }；引用 ID 不变，模型供应商与 MCP 工具下次调用即使用新内容。`"
      />
      <el-form ref="rotateFormRef" :model="rotateForm" :rules="rotateRules" label-width="88px">
        <el-form-item label="新内容" prop="value">
          <el-input
            v-model="rotateForm.value"
            type="password"
            show-password
            autocomplete="new-password"
            placeholder="粘贴新的 API Key"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="rotateVisible = false">取消</el-button>
        <el-button type="primary" :loading="rotateSubmitting" @click="submitRotate">
          轮换
        </el-button>
      </template>
    </el-dialog>

    <el-drawer v-model="usageVisible" title="凭据引用" size="480px" destroy-on-close>
      <div v-if="usageTarget" class="usage-head">
        <div class="usage-name">{{ usageTarget.name }}</div>
        <div class="masked code-line">{{ usageTarget.code }}</div>
        <el-tag size="small" effect="plain">{{ categoryLabel(usageTarget.category) }}</el-tag>
      </div>

      <el-alert
        v-if="usageError"
        :title="usageError"
        type="error"
        show-icon
        :closable="false"
        class="alert"
      />

      <div v-loading="usageLoading" class="usage-body">
        <template v-if="usage">
          <div class="usage-total">
            共 {{ usage.total }} 处引用；改分类或停用前请先确认影响面。
          </div>

          <div class="usage-section">
            <div class="usage-title">模型供应商（{{ usage.providers.length }}）</div>
            <el-empty
              v-if="!usage.providers.length"
              description="没有供应商引用"
              :image-size="56"
            />
            <ul v-else class="usage-list">
              <li v-for="item in usage.providers" :key="item.id">{{ item.name }}</li>
            </ul>
          </div>

          <div class="usage-section">
            <div class="usage-title">工具版本（{{ usage.tool_versions.length }}）</div>
            <el-empty
              v-if="!usage.tool_versions.length"
              description="没有工具引用"
              :image-size="56"
            />
            <ul v-else class="usage-list">
              <li v-for="item in usage.tool_versions" :key="`${item.tool_id}-${item.version_no}`">
                <span class="mono">{{ item.tool_code }}</span>
                <span class="usage-sep">·</span>
                <span>{{ item.tool_name }}</span>
                <span class="usage-version">v{{ item.version_no }}</span>
                <el-tag v-if="item.is_latest" size="small" type="success" effect="plain">
                  最新
                </el-tag>
              </li>
            </ul>
          </div>
        </template>
      </div>
    </el-drawer>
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
  margin: 0;
}

.page-hint {
  margin: 4px 0 0;
  font-size: 12px;
  color: #8a93a5;
}

.actions {
  display: flex;
  gap: 8px;
}

.search {
  width: 220px;
}

.category-filter {
  width: 130px;
}

.banner-action {
  margin-top: 8px;
}

.alert {
  margin-bottom: 12px;
}

.dialog-error {
  margin-bottom: 12px;
}

.dialog-hint {
  margin-top: -4px;
}

.masked {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  letter-spacing: 1px;
  color: #5a6478;
}

/* 表格里的标识是引用键，等宽但不做掩码那种字距拉伸 */
.code-line {
  margin-top: 2px;
  font-size: 12px;
  letter-spacing: normal;
  color: #9aa3b5;
}

.category-select {
  width: 100%;
}

.option-hint {
  margin-left: 8px;
  font-size: 12px;
  color: #9aa3b5;
}

.muted {
  font-size: 12px;
  color: #9aa3b5;
}

.usage-head {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
  margin-bottom: 12px;
}

.usage-name {
  font-size: 15px;
  font-weight: 600;
}

.usage-body {
  min-height: 120px;
}

.usage-total {
  margin-bottom: 12px;
  font-size: 13px;
  color: #5a6478;
}

.usage-section {
  margin-bottom: 12px;
}

.usage-title {
  margin-bottom: 6px;
  font-weight: 600;
}

.usage-list {
  margin: 0;
  padding-left: 18px;
  font-size: 13px;
  line-height: 1.9;
}

.usage-sep {
  margin: 0 4px;
  color: #c0c4cc;
}

.usage-version {
  margin-left: 6px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  color: #5a6478;
}
</style>
