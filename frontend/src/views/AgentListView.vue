<script setup lang="ts">
import { ElMessage, ElMessageBox, type FormInstance, type FormRules } from 'element-plus'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { isNavigationFailure, NavigationFailureType, useRoute, useRouter } from 'vue-router'

import { ApiError, describeError } from '@/api/client'
import {
  activateAgent,
  createAgent,
  deactivateAgent,
  deleteAgent,
  ENVIRONMENTS,
  listAgents,
  setAgentListing,
  type Agent,
  type AgentEnvironmentState,
  type AgentStatus,
  type AgentType,
  type Environment,
} from '@/api/endpoints'
import { useSessionStore } from '@/stores/session'
import ListingAccessDialog from '@/components/ListingAccessDialog.vue'
import AgentAvatarDialog from '@/components/AgentAvatarDialog.vue'
import AgentAvatar from '@/components/AgentAvatar.vue'

const route = useRoute()
const router = useRouter()
const session = useSessionStore()

const STATUS_OPTIONS: AgentStatus[] = ['DRAFT', 'ACTIVE', 'INACTIVE', 'ARCHIVED']
const TYPE_OPTIONS: AgentType[] = ['CHAT']

const agents = ref<Agent[]>([])
const total = ref(0)
const loading = ref(false)
const error = ref<string | null>(null)
let loadToken = 0

const dialogVisible = ref(false)
const creating = ref(false)
const createError = ref<string | null>(null)
const codeError = ref('')
const formRef = ref<FormInstance>()
const form = ref({ code: '', name: '', description: '', tags: [] as string[] })

const canManage = computed(() => session.can('agent:manage'))

/** 正在启停 / 删除的行，避免整表 loading 与重复点击。 */
const togglingId = ref<string | null>(null)
const deletingId = ref<string | null>(null)
const listingId = ref<string | null>(null)
const accessVisible = ref(false)
const accessAgent = ref<Agent | null>(null)

const avatarVisible = ref(false)
const avatarAgent = ref<Agent | null>(null)

function openAvatar(row: Agent): void {
  avatarAgent.value = row
  avatarVisible.value = true
}

function onAvatarSaved(updated: Agent): void {
  const row = agents.value.find((item) => item.id === updated.id)
  if (row) Object.assign(row, updated)
  ElMessage.success(`${updated.name} 的头像已更新`)
}

function openAccess(row: Agent): void {
  accessAgent.value = row
  accessVisible.value = true
}

function listingUnavailable(row: Agent): boolean {
  return Boolean(row.listing?.listed) && !envState(row, 'PROD')
}

async function toggleListing(row: Agent): Promise<void> {
  const next = !Boolean(row.listing?.listed)
  listingId.value = row.id
  try {
    await setAgentListing(row.id, { listed: next })
    ElMessage.success(`${row.code} 已${next ? '上架' : '下架'}`)
    await load()
  } catch (err) {
    if (err instanceof ApiError && err.code === 'AGENT_NOT_PUBLISHED_IN_PROD') {
      ElMessage.warning('该 Agent 尚未发布到 PROD，无法上架；请先发布 PROD 版本')
    } else {
      ElMessage.error(describeError(err))
    }
    await load()
  } finally {
    listingId.value = null
  }
}

const rules: FormRules = {
  code: [
    { required: true, message: '请输入编码', trigger: 'blur' },
    {
      pattern: /^[A-Za-z0-9_.-]{1,64}$/,
      message: '1~64 位，仅允许字母、数字与 _ . -',
      trigger: 'blur',
    },
  ],
  name: [{ required: true, message: '请输入名称', trigger: 'blur' }],
}

function firstQuery(key: string): string {
  const value = route.query[key]
  return typeof value === 'string' ? value : ''
}

function parsePage(value: string): number {
  const parsed = Number(value)
  return Number.isInteger(parsed) && parsed > 0 ? parsed : 1
}

const page = ref(parsePage(firstQuery('page')))
const pageSize = ref([10, 20, 50].includes(Number(firstQuery('page_size')))
  ? Number(firstQuery('page_size'))
  : 20)

const statusFilter = ref<AgentStatus | ''>(
  STATUS_OPTIONS.includes(firstQuery('status') as AgentStatus)
    ? (firstQuery('status') as AgentStatus)
    : '',
)
const typeFilter = ref<AgentType | ''>(
  TYPE_OPTIONS.includes(firstQuery('type') as AgentType)
    ? (firstQuery('type') as AgentType)
    : '',
)
const tagFilter = ref(firstQuery('tag'))
const keyword = ref(firstQuery('q'))

const hasFilters = computed(
  () => Boolean(statusFilter.value || typeFilter.value || tagFilter.value.trim() || keyword.value.trim()),
)

function buildQuery(nextPage = page.value): Record<string, string> {
  const query: Record<string, string> = {
    page: String(nextPage),
    page_size: String(pageSize.value),
  }
  if (statusFilter.value) query.status = statusFilter.value
  if (typeFilter.value) query.type = typeFilter.value
  if (tagFilter.value.trim()) query.tag = tagFilter.value.trim()
  if (keyword.value.trim()) query.q = keyword.value.trim()
  return query
}

function syncRouteQuery() {
  page.value = parsePage(firstQuery('page'))
  pageSize.value = [10, 20, 50].includes(Number(firstQuery('page_size')))
    ? Number(firstQuery('page_size'))
    : 20
  statusFilter.value = STATUS_OPTIONS.includes(firstQuery('status') as AgentStatus)
    ? (firstQuery('status') as AgentStatus)
    : ''
  typeFilter.value = TYPE_OPTIONS.includes(firstQuery('type') as AgentType)
    ? (firstQuery('type') as AgentType)
    : ''
  tagFilter.value = firstQuery('tag')
  keyword.value = firstQuery('q')
}

/** 筛选或分页条件写入地址栏，随后按同一条件请求列表。 */
async function navigate(nextPage = page.value): Promise<void> {
  try {
    const current = router.currentRoute.value
    if (current.name !== route.name) return
    const nextQuery = buildQuery(nextPage)
    const failure = await router.push({ query: nextQuery })
    if (failure && !isNavigationFailure(failure, NavigationFailureType.duplicated)) return
  } catch {
    // 导航被取消或离开当前页面时，不发起列表请求。
  }
}

function search(): void {
  void navigate(1)
}

function reset(): void {
  statusFilter.value = ''
  typeFilter.value = ''
  tagFilter.value = ''
  keyword.value = ''
  pageSize.value = 20
  void navigate(1)
}

function onPageChange(value: number): void {
  if (value !== page.value) void navigate(value)
}

function onSizeChange(value: number): void {
  pageSize.value = value
  void navigate(1)
}

function statusType(status: AgentStatus): 'success' | 'warning' | 'info' | 'danger' {
  if (status === 'ACTIVE') return 'success'
  if (status === 'DRAFT') return 'warning'
  if (status === 'ARCHIVED') return 'danger'
  return 'info'
}

function statusLabel(status: AgentStatus): string {
  if (status === 'ACTIVE') return '启用中'
  if (status === 'DRAFT') return '草稿'
  if (status === 'ARCHIVED') return '已归档'
  return '已停用'
}

/** 只有真正发布过的 Agent 才有启用/停用语义，草稿与归档走状态标签。 */
function canToggle(row: Agent): boolean {
  return row.status === 'ACTIVE' || row.status === 'INACTIVE'
}

async function toggleStatus(row: Agent, active: boolean): Promise<void> {
  if (!active) {
    try {
      await ElMessageBox.confirm(
        `停用后 ${row.code} 在所有环境的新调用都会被拒绝（AGENT_INACTIVE），发布指针保持不变。确定停用吗？`,
        '停用 Agent',
        { type: 'warning', confirmButtonText: '停用', cancelButtonText: '取消' },
      )
    } catch {
      return
    }
  }
  togglingId.value = row.id
  try {
    await (active ? activateAgent(row.id) : deactivateAgent(row.id))
    ElMessage.success(`${row.code} 已${active ? '启用' : '停用'}`)
    await load()
  } catch (err) {
    if (err instanceof ApiError && err.code === 'AGENT_NOT_PUBLISHED') {
      ElMessage.warning('该 Agent 尚未发布到任何环境，无法启用；请先发布版本')
      await load()
      return
    }
    ElMessage.error(describeError(err))
    await load()
  } finally {
    togglingId.value = null
  }
}

async function removeAgent(row: Agent): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `删除后 ${row.code} 会立即从列表消失、所有环境的新调用被拒绝，编码可被重新使用；版本、发布与运行历史仍保留。确定删除吗？`,
      '删除 Agent',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  deletingId.value = row.id
  try {
    await deleteAgent(row.id)
    ElMessage.success(`已删除 Agent ${row.code}`)
    await load()
  } catch (err) {
    ElMessage.error(describeError(err))
    await load()
  } finally {
    deletingId.value = null
  }
}

function envState(row: Agent, env: Environment): AgentEnvironmentState | null {
  return row.environments?.[env] ?? null
}

function formatTime(value: string): string {
  return new Date(value).toLocaleString()
}

async function load(query = buildQuery(page.value)): Promise<void> {
  const token = ++loadToken
  loading.value = true
  error.value = null
  try {
    const result = await listAgents({
      page: Number(query.page),
      page_size: Number(query.page_size),
      status: (query.status as AgentStatus) || undefined,
      type: (query.type as AgentType) || undefined,
      tag: query.tag || undefined,
      q: query.q || undefined,
    })
    if (token !== loadToken) return
    agents.value = result.items
    total.value = result.total
  } catch (err) {
    if (token !== loadToken) return
    agents.value = []
    total.value = 0
    error.value = describeError(err)
  } finally {
    if (token === loadToken) loading.value = false
  }
}

function openCreate(): void {
  form.value = { code: '', name: '', description: '', tags: [] }
  codeError.value = ''
  createError.value = null
  dialogVisible.value = true
}

async function submit(): Promise<void> {
  if (!formRef.value) return
  codeError.value = ''
  createError.value = null
  const valid = await formRef.value.validate().catch(() => false)
  if (!valid) return

  creating.value = true
  try {
    const created = await createAgent({
      code: form.value.code.trim(),
      name: form.value.name.trim(),
      description: form.value.description.trim() || null,
      tags: [...new Set(form.value.tags.map((tag) => tag.trim()).filter(Boolean))],
      type: 'CHAT',
    })
    dialogVisible.value = false
    ElMessage.success(`已创建 Agent ${created.code}`)
    await router.push(`/agents/${created.id}`)
  } catch (err) {
    if (err instanceof ApiError) {
      if (err.code === 'CONFLICT') {
        // 后端 CONFLICT 不带 details，按语义定位到编码字段。
        codeError.value = '该编码已存在，请换一个'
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

function onRouteQueryChange(): void {
  syncRouteQuery()
  void load(buildQuery(parsePage(firstQuery('page'))))
}

watch(() => route.query, onRouteQueryChange, { deep: true })
onMounted(load)
onBeforeUnmount(() => {
  loadToken += 1
  loading.value = false
})
</script>

<template>
  <div>
    <div class="page-head">
      <h2 class="page-title">Agent 管理</h2>
      <div class="actions">
        <el-button :loading="loading" @click="load">刷新</el-button>
        <el-button type="primary" plain @click="router.push('/plaza')">前往广场</el-button>
        <el-button v-if="canManage" type="primary" @click="openCreate">新建 Agent</el-button>
      </div>
    </div>

    <el-card shadow="never" class="filter-card">
      <div class="filters">
        <el-input
          v-model="keyword"
          placeholder="按编码 / 名称搜索"
          clearable
          class="search"
          @keyup.enter="search"
          @clear="search"
        />
        <el-input
          v-model="tagFilter"
          placeholder="按标签筛选"
          clearable
          class="search"
          @keyup.enter="search"
          @clear="search"
        />
        <el-select v-model="statusFilter" placeholder="全部状态" clearable class="select" @change="search">
          <el-option
            v-for="item in STATUS_OPTIONS"
            :key="item"
            :label="statusLabel(item)"
            :value="item"
          />
        </el-select>
        <el-select v-model="typeFilter" placeholder="全部类型" clearable class="select" @change="search">
          <el-option v-for="item in TYPE_OPTIONS" :key="item" :label="item" :value="item" />
        </el-select>
        <el-button type="primary" @click="search">查询</el-button>
        <el-button v-if="hasFilters" @click="reset">清空筛选</el-button>
      </div>
    </el-card>

    <el-alert v-if="error" type="error" show-icon :closable="false" class="error-box">
      <template #title>
        <div class="error-title">
          <span>{{ error }}</span>
          <el-button size="small" @click="load">重试</el-button>
        </div>
      </template>
    </el-alert>

    <el-card shadow="never" class="table-card">
      <el-table v-loading="loading" :data="agents" stripe row-key="id">
        <el-table-column prop="code" label="编码" width="180" />
        <el-table-column label="名称" min-width="190" show-overflow-tooltip>
          <template #default="{ row }">
            <div class="agent-name"><AgentAvatar :avatar-key="row.avatar_key" :size="30" decorative />{{ row.name }}</div>
          </template>
        </el-table-column>
        <el-table-column label="类型" width="90">
          <template #default="{ row }">{{ row.type }}</template>
        </el-table-column>
        <el-table-column label="状态" width="120">
          <template #default="{ row }">
            <el-switch
              v-if="canManage && canToggle(row)"
              :model-value="row.status === 'ACTIVE'"
              :loading="togglingId === row.id"
              :disabled="togglingId === row.id"
              inline-prompt
              active-text="启用"
              inactive-text="停用"
              @change="(value: string | number | boolean) => toggleStatus(row, Boolean(value))"
            />
            <el-tag v-else :type="statusType(row.status)" size="small">
              {{ statusLabel(row.status) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column
          v-for="env in ENVIRONMENTS"
          :key="env"
          :label="env"
          width="110"
          align="center"
        >
          <template #default="{ row }">
            <el-tooltip
              v-if="envState(row, env)"
              :content="`发布于 ${formatTime(envState(row, env)!.released_at)}`"
              placement="top"
            >
              <el-tag type="success" size="small" effect="plain">
                v{{ envState(row, env)!.version_no }}
              </el-tag>
            </el-tooltip>
            <span v-else class="unpublished">未发布</span>
          </template>
        </el-table-column>
        <el-table-column prop="tags" label="标签" min-width="140">
          <template #default="{ row }">
            <el-tag v-for="tag in row.tags" :key="tag" size="small" type="info" class="tag">
              {{ tag }}
            </el-tag>
            <span v-if="!row.tags.length" class="unpublished">—</span>
          </template>
        </el-table-column>
        <el-table-column label="广场" width="198">
          <template #default="{ row }">
            <div class="listing-state">
              <el-tag :type="Boolean(row.listing?.listed) ? 'success' : 'info'" size="small" effect="plain">
                {{ Boolean(row.listing?.listed) ? '已上架' : '未上架' }}
              </el-tag>
              <el-tooltip
                v-if="listingUnavailable(row)"
                content="PROD 没有生效版本，广场暂不展示；请先发布 PROD"
                placement="top"
              >
                <span class="listing-warning">待发布 PROD</span>
              </el-tooltip>
              <span v-else-if="Boolean(row.listing?.listed) && row.status === 'INACTIVE'" class="listing-note">停用中暂不展示</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column prop="updated_at" label="更新时间" width="180">
          <template #default="{ row }">{{ formatTime(row.updated_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="480" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="router.push(`/agents/${row.id}`)">
              配置
            </el-button>
            <el-button link type="primary" @click="router.push(`/agents/${row.id}/versions`)">
              版本
            </el-button>
            <el-button link type="primary" @click="router.push(`/agents/${row.id}/invoke`)">
              试调
            </el-button>
            <el-button link type="primary" @click="router.push(`/playground?agentId=${row.id}`)">
              调试
            </el-button>
            <el-button
              v-if="canManage"
              link
              type="primary"
              :loading="listingId === row.id"
              :disabled="listingId === row.id || (!Boolean(row.listing?.listed) && !envState(row, 'PROD'))"
              @click="toggleListing(row)"
            >
              {{ Boolean(row.listing?.listed) ? '下架' : '上架' }}
            </el-button>
            <el-button v-if="canManage" link type="primary" @click="openAvatar(row)">
              头像
            </el-button>
            <el-button v-if="canManage" link type="primary" @click="openAccess(row)">
              可见范围
            </el-button>
            <el-button
              v-if="canManage"
              link
              type="danger"
              :loading="deletingId === row.id"
              @click="removeAgent(row)"
            >
              删除
            </el-button>
          </template>
        </el-table-column>
      </el-table>

      <el-empty
        v-if="!loading && !error && !agents.length"
        :description="hasFilters ? '没有符合条件的 Agent。' : '暂无 Agent。'"
      >
        <el-button v-if="hasFilters" @click="reset">清空筛选</el-button>
        <el-button v-else-if="canManage" type="primary" @click="openCreate">新建 Agent</el-button>
      </el-empty>

      <div v-if="total > 0" class="pager">
        <el-pagination
          :current-page="page"
          :page-size="pageSize"
          :page-sizes="[10, 20, 50]"
          :total="total"
          layout="total, sizes, prev, pager, next, jumper"
          background
          @current-change="onPageChange"
          @size-change="onSizeChange"
        />
      </div>
    </el-card>

    <el-dialog v-model="dialogVisible" title="新建 Agent" width="520px">
      <el-alert
        v-if="createError"
        :title="createError"
        type="error"
        show-icon
        :closable="false"
        class="dialog-error"
      />
      <el-form ref="formRef" :model="form" :rules="rules" label-width="72px">
        <el-form-item label="编码" prop="code" :error="codeError || undefined">
          <el-input
            v-model="form.code"
            placeholder="如 support_agent"
            maxlength="64"
            @input="codeError = ''"
          />
        </el-form-item>
        <el-form-item label="名称" prop="name">
          <el-input v-model="form.name" placeholder="如 客服助手" maxlength="160" />
        </el-form-item>
        <el-form-item label="描述" prop="description">
          <el-input
            v-model="form.description"
            type="textarea"
            :autosize="{ minRows: 2, maxRows: 4 }"
            placeholder="可选"
          />
        </el-form-item>
        <el-form-item label="标签" prop="tags">
          <el-select
            v-model="form.tags"
            multiple
            filterable
            allow-create
            default-first-option
            :reserve-keyword="false"
            placeholder="输入后回车添加，可留空"
            class="tag-input"
          />
        </el-form-item>
      </el-form>
      <p class="page-hint">创建后进入配置页选择模型与 Prompt 并保存，才会生成 v1。</p>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="creating" @click="submit">创建</el-button>
      </template>
    </el-dialog>

    <ListingAccessDialog
      v-model="accessVisible"
      :agent="accessAgent"
      :listed="Boolean(accessAgent?.listing?.listed)"
    />
    <AgentAvatarDialog
      v-if="canManage"
      v-model="avatarVisible"
      :agent="avatarAgent"
      @saved="onAvatarSaved"
    />
  </div>
</template>

<style scoped>
.page-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 16px;
}

.page-head .page-title {
  margin: 0;
}

.actions {
  display: flex;
  gap: 8px;
}

.filter-card {
  margin-bottom: 16px;
  border-radius: 10px;
}

.filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.search {
  width: 220px;
}

.select {
  width: 150px;
}

.table-card {
  border-radius: 10px;
}

.error-box {
  margin-bottom: 16px;
}

.error-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}

.unpublished {
  color: #9aa1b1;
  font-size: 12px;
}

.tag {
  margin-right: 4px;
}

.pager {
  display: flex;
  justify-content: flex-end;
  padding-top: 16px;
}

.dialog-error {
  margin-bottom: 12px;
}

.agent-name {
  display: flex;
  align-items: center;
  gap: 9px;
  min-width: 0;
}
.tag-input {
  width: 100%;
}
</style>
