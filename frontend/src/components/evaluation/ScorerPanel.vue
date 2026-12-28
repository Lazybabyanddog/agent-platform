<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'

import {
  createScorer,
  createScorerVersion,
  getScorer,
  getScorerVersion,
  listScorerVersions,
  listScorers,
  updateScorer,
  type Scorer,
  type ScorerEditInput,
  type ScorerListItem,
  type ScorerVersion,
} from '@/api/endpoints'
import { useSessionStore } from '@/stores/session'

import { errorDetailLines, formatEvalError, formatTime } from './utils'

type CheckType =
  | 'contains'
  | 'not_contains'
  | 'regex'
  | 'non_empty'
  | 'section_present'
  | 'numeric_compare'

interface CheckFormItem {
  id: string
  type: CheckType
  valueText: string
  operator: string
  maxText: string
  pattern: string
  weight: number
  required: boolean
}

const CHECK_TYPE_OPTIONS: { label: string; value: CheckType }[] = [
  { label: '包含 contains', value: 'contains' },
  { label: '不包含 not_contains', value: 'not_contains' },
  { label: '正则 regex', value: 'regex' },
  { label: '非空 non_empty', value: 'non_empty' },
  { label: '章节存在 section_present', value: 'section_present' },
  { label: '数值比较 numeric_compare', value: 'numeric_compare' },
]

const session = useSessionStore()
const canManage = computed(() => session.can('evaluation:scorer:manage'))

const scorers = ref<ScorerListItem[]>([])
const loadingList = ref(false)
const selectedId = ref<string | null>(null)
const detail = ref<Scorer | null>(null)
const versions = ref<ScorerVersion[]>([])
const detailLoading = ref(false)
const versionNotice = ref('')
const versionErrorLines = ref<string[]>([])

const formDrawerVisible = ref(false)
const formMode = ref<'create' | 'edit'>('create')
const editingId = ref<string | null>(null)
const saving = ref(false)
const formErrors = ref<string[]>([])
const formErrorTitle = ref('')
const rawMode = ref(false)
const rawRulesText = ref('')

const form = reactive({
  code: '',
  name: '',
  type: 'RULE' as string,
  prompt_template: '',
  check_scope_text: 'output',
  min_score: 60,
  max_score: 100,
  pass_score_enabled: false,
  pass_score: 60,
  checks_enabled: true,
  checks: [] as CheckFormItem[],
  output: {
    type: 'final_output' as string,
    tool_code: '',
    field: '',
    occurrence: 'last_success',
    fallback_to_final_output: false,
  },
  named: {
    enabled: false,
    required_sections_text: '',
    risk_categories_text: '',
    disclaimer: '',
    min_tool_calls: null as number | null,
    require_ref_id: false,
    require_source_appendix: false,
    require_mock_fixture: false,
    required_skill_codes_text: '',
    key_metrics_text: '',
  },
})

const versionDrawerVisible = ref(false)
const selectedVersion = ref<ScorerVersion | null>(null)
const versionDetailLoading = ref(false)

function splitList(text: string): string[] {
  return Array.from(
    new Set(
      text
        .split(/[,，\n]/)
        .map((item) => item.trim())
        .filter(Boolean),
    ),
  )
}

function newCheck(type: CheckType = 'contains'): CheckFormItem {
  return {
    id: '',
    type,
    valueText: type === 'non_empty' ? '' : '',
    operator: 'gte',
    maxText: '',
    pattern: '',
    weight: 1,
    required: true,
  }
}

function buildRulesFromForm(): Record<string, unknown> {
  const rules: Record<string, unknown> = {}
  if (form.output.type !== 'final_output') {
    const occurrence: string | number = /^\d+$/.test(form.output.occurrence)
      ? Number(form.output.occurrence)
      : form.output.occurrence
    rules.output_source = {
      type: form.output.type,
      tool_code: form.output.tool_code.trim(),
      field: form.output.field.trim(),
      occurrence,
      fallback_to_final_output: form.output.fallback_to_final_output,
    }
  } else {
    rules.output_source = { type: 'final_output' }
  }
  if (form.pass_score_enabled) {
    rules.pass_score = form.pass_score
  }
  if (form.checks_enabled && form.checks.length) {
    rules.checks = form.checks.map((item) => {
      const entry: Record<string, unknown> = {
        type: item.type,
        weight: item.weight,
        required: item.required,
      }
      if (item.id.trim()) entry.id = item.id.trim()
      if (item.type !== 'non_empty') {
        entry.value =
          item.type === 'numeric_compare' ? Number(item.valueText) : item.valueText
      }
      if (item.type === 'numeric_compare') {
        entry.operator = item.operator
        if (item.operator === 'between') entry.max = Number(item.maxText)
        if (item.pattern.trim()) entry.pattern = item.pattern.trim()
      }
      return entry
    })
  }
  if (form.named.enabled) {
    const sections = splitList(form.named.required_sections_text)
    const risks = splitList(form.named.risk_categories_text)
    const skills = splitList(form.named.required_skill_codes_text)
    if (sections.length) rules.required_sections = sections
    if (risks.length) rules.risk_categories = risks
    if (form.named.disclaimer.trim()) rules.disclaimer = form.named.disclaimer.trim()
    if (form.named.min_tool_calls !== null) rules.min_tool_calls = form.named.min_tool_calls
    if (form.named.require_ref_id) rules.require_ref_id = true
    if (form.named.require_source_appendix) rules.require_source_appendix = true
    if (form.named.require_mock_fixture) rules.require_mock_fixture = true
    if (skills.length) rules.required_skill_codes = skills
    if (form.named.key_metrics_text.trim()) {
      try {
        rules.key_metrics = JSON.parse(form.named.key_metrics_text)
      } catch {
        throw new Error('星财富 key_metrics JSON 格式不合法，请修正后再保存')
      }
    }
  }
  return rules
}

function fillFormFromRules(rules: Record<string, unknown>, target = form): void {
  target.checks = []
  target.checks_enabled = false
  target.pass_score_enabled = rules.pass_score !== undefined
  if (target.pass_score_enabled) target.pass_score = Number(rules.pass_score)

  const src = (rules.output_source as Record<string, unknown> | undefined) ?? {}
  target.output = {
    type: String(src.type ?? 'final_output'),
    tool_code: String(src.tool_code ?? ''),
    field: String(src.field ?? ''),
    occurrence: String(src.occurrence ?? 'last_success'),
    fallback_to_final_output: Boolean(src.fallback_to_final_output),
  }

  const checks = Array.isArray(rules.checks) ? (rules.checks as Record<string, unknown>[]) : []
  if (checks.length) target.checks_enabled = true
  target.checks = checks.map((raw) => ({
    id: String(raw.id ?? ''),
    type: (raw.type as CheckType) ?? 'contains',
    valueText: raw.value === undefined ? '' : String(raw.value),
    operator: String(raw.operator ?? 'gte'),
    maxText: raw.max === undefined ? '' : String(raw.max),
    pattern: String(raw.pattern ?? ''),
    weight: Number(raw.weight ?? 1),
    required: raw.required !== false,
  }))

  target.named = {
    enabled: false,
    required_sections_text: '',
    risk_categories_text: '',
    disclaimer: '',
    min_tool_calls: null,
    require_ref_id: false,
    require_source_appendix: false,
    require_mock_fixture: false,
    required_skill_codes_text: '',
    key_metrics_text: '',
  }
  const namedKeys = [
    'required_sections',
    'risk_categories',
    'disclaimer',
    'min_tool_calls',
    'require_ref_id',
    'require_source_appendix',
    'require_mock_fixture',
    'required_skill_codes',
    'key_metrics',
  ]
  if (namedKeys.some((key) => rules[key] !== undefined)) {
    target.named.enabled = true
    target.named.required_sections_text = Array.isArray(rules.required_sections)
      ? (rules.required_sections as string[]).join(', ')
      : ''
    target.named.risk_categories_text = Array.isArray(rules.risk_categories)
      ? (rules.risk_categories as string[]).join(', ')
      : ''
    target.named.disclaimer = String(rules.disclaimer ?? '')
    target.named.min_tool_calls =
      typeof rules.min_tool_calls === 'number' ? rules.min_tool_calls : null
    target.named.require_ref_id = Boolean(rules.require_ref_id)
    target.named.require_source_appendix = Boolean(rules.require_source_appendix)
    target.named.require_mock_fixture = Boolean(rules.require_mock_fixture)
    target.named.required_skill_codes_text = Array.isArray(rules.required_skill_codes)
      ? (rules.required_skill_codes as string[]).join(', ')
      : ''
    target.named.key_metrics_text = rules.key_metrics
      ? JSON.stringify(rules.key_metrics, null, 2)
      : ''
  }
}

function fillGenericExample(): void {
  rawMode.value = false
  form.type = 'RULE'
  form.min_score = 60
  form.max_score = 100
  form.prompt_template = '按配置的 checks 逐项核验正文中的结论与风险提示关键词，并给出加权得分。'
  form.check_scope_text = 'output'
  form.pass_score_enabled = true
  form.pass_score = 60
  form.checks_enabled = true
  form.checks = [
    { ...newCheck('contains'), id: 'has_conclusion', valueText: '结论', weight: 1 },
    { ...newCheck('non_empty'), id: 'non_empty_output', weight: 1 },
  ]
  form.output = {
    type: 'final_output',
    tool_code: '',
    field: '',
    occurrence: 'last_success',
    fallback_to_final_output: false,
  }
  form.named.enabled = false
  if (!form.code) form.code = `rule-checks-${Date.now().toString(36).slice(-4)}`
  if (!form.name) form.name = '通用规则评分器'
}

function fillXingcaifuExample(): void {
  rawMode.value = false
  form.type = 'RULE'
  form.min_score = 60
  form.max_score = 100
  form.prompt_template =
    '按 rules 核验星财富投研报告的必需章节、ref_id 与关键指标、风险覆盖及轨迹中的工具调用与 Skill 版本。'
  form.check_scope_text =
    'report.sections, report.ref_id, report.key_metrics, trace.tool_calls, trace.applied_skills'
  form.pass_score_enabled = false
  form.checks_enabled = false
  form.checks = []
  form.output = {
    type: 'tool_input',
    tool_code: 'research.save_report',
    field: 'content',
    occurrence: 'last_success',
    fallback_to_final_output: false,
  }
  form.named = {
    enabled: true,
    required_sections_text: '行情表现, 财务与估值, 近期重大新闻, 6–12 个月风险清单',
    risk_categories_text: '宏观与利率, 竞争与替代, 供应链, 估值与情绪',
    disclaimer: '仅供参考，不构成投资建议',
    min_tool_calls: 5,
    require_ref_id: true,
    require_source_appendix: true,
    require_mock_fixture: true,
    required_skill_codes_text:
      'research.market, research.fundamentals, research.news, research.industry, research.risk, research.report',
    key_metrics_text: '',
  }
  if (!form.code) form.code = `xcf-rules-${Date.now().toString(36).slice(-4)}`
  if (!form.name) form.name = '星财富规则评分器'
}

function toggleRawMode(): void {
  if (!rawMode.value) {
    try {
      rawRulesText.value = JSON.stringify(buildRulesFromForm(), null, 2)
      rawMode.value = true
    } catch (error) {
      ElMessage.error(error instanceof Error ? error.message : String(error))
    }
  } else {
    rawMode.value = false
  }
}

async function loadScorers(keepSelection = true): Promise<void> {
  loadingList.value = true
  try {
    scorers.value = await listScorers()
    const nextId =
      keepSelection && scorers.value.some((s) => s.id === selectedId.value)
        ? selectedId.value
        : (scorers.value[0]?.id ?? null)
    selectedId.value = nextId
    if (nextId) await loadDetail(nextId)
    else {
      detail.value = null
      versions.value = []
    }
  } catch (error) {
    ElMessage.error(formatEvalError(error))
  } finally {
    loadingList.value = false
  }
}

async function selectScorer(id: string): Promise<void> {
  selectedId.value = id
  await loadDetail(id)
}

async function loadDetail(id: string): Promise<void> {
  detailLoading.value = true
  versionNotice.value = ''
  try {
    const [d, v] = await Promise.all([getScorer(id), listScorerVersions(id)])
    detail.value = d
    versions.value = v
  } catch (error) {
    ElMessage.error(formatEvalError(error))
  } finally {
    detailLoading.value = false
  }
}

function resetForm(): void {
  form.code = ''
  form.name = ''
  form.type = 'RULE'
  form.prompt_template = ''
  form.check_scope_text = 'output'
  form.min_score = 60
  form.max_score = 100
  form.pass_score_enabled = false
  form.pass_score = 60
  form.checks_enabled = true
  form.checks = [newCheck('contains')]
  form.output = {
    type: 'final_output',
    tool_code: '',
    field: '',
    occurrence: 'last_success',
    fallback_to_final_output: false,
  }
  form.named = {
    enabled: false,
    required_sections_text: '',
    risk_categories_text: '',
    disclaimer: '',
    min_tool_calls: null,
    require_ref_id: false,
    require_source_appendix: false,
    require_mock_fixture: false,
    required_skill_codes_text: '',
    key_metrics_text: '',
  }
  formErrors.value = []
  formErrorTitle.value = ''
  rawMode.value = false
  rawRulesText.value = ''
}

function openCreate(): void {
  if (!canManage.value) return
  resetForm()
  formMode.value = 'create'
  editingId.value = null
  fillGenericExample()
  formErrors.value = []
  formDrawerVisible.value = true
}

function openEdit(): void {
  if (!canManage.value || !detail.value) return
  resetForm()
  formMode.value = 'edit'
  editingId.value = detail.value.id
  form.code = detail.value.code
  form.name = detail.value.name
  form.type = detail.value.type
  form.prompt_template = detail.value.prompt_template
  form.check_scope_text = detail.value.check_scope.join(', ')
  form.min_score = detail.value.min_score
  form.max_score = detail.value.max_score
  fillFormFromRules(detail.value.rules ?? {})
  formDrawerVisible.value = true
}

async function submitForm(): Promise<void> {
  if (!canManage.value) return
  formErrors.value = []
  formErrorTitle.value = ''

  let rules: Record<string, unknown>
  if (rawMode.value) {
    try {
      const parsed: unknown = JSON.parse(rawRulesText.value)
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
        formErrors.value = ['rules JSON 必须是对象 {}']
        return
      }
      rules = parsed as Record<string, unknown>
    } catch (error) {
      formErrors.value = [error instanceof Error ? error.message : String(error)]
      return
    }
  } else {
    try {
      rules = buildRulesFromForm()
    } catch (error) {
      formErrors.value = [error instanceof Error ? error.message : String(error)]
      return
    }
  }

  saving.value = true
  try {
    if (formMode.value === 'create') {
      const created = await createScorer({
        code: form.code.trim(),
        name: form.name.trim(),
        type: form.type as Scorer['type'],
        rules,
        prompt_template: form.prompt_template,
        check_scope: splitList(form.check_scope_text),
        min_score: form.min_score,
        max_score: form.max_score,
      })
      formDrawerVisible.value = false
      await loadScorers(false)
      selectedId.value = created.id
      await loadDetail(created.id)
      ElMessage.success('评分器已创建，可点击「生成版本」固化首个版本')
    } else if (editingId.value) {
      const body: ScorerEditInput = {
        type: form.type as Scorer['type'],
        rules,
        prompt_template: form.prompt_template,
        check_scope: splitList(form.check_scope_text),
        min_score: form.min_score,
        max_score: form.max_score,
      }
      const updated = await updateScorer(editingId.value, body)
      detail.value = updated
      formDrawerVisible.value = false
      await loadScorers()
      await loadDetail(updated.id)
      ElMessage.success('评分器工作稿已更新，点击「生成版本」固化新版本')
    }
  } catch (error) {
    // SCORER_INVALID / SCORER_UNCHANGED 等错误：保留抽屉与全部表单编辑内容并展示字段定位
    formErrorTitle.value = formatEvalError(error)
    formErrors.value = errorDetailLines(error)
  } finally {
    saving.value = false
  }
}

async function generateVersion(): Promise<void> {
  if (!detail.value || !canManage.value) return
  versionNotice.value = ''
  versionErrorLines.value = []
  try {
    const version = await createScorerVersion(detail.value.id)
    ElMessage.success(`已生成评分器版本 v${version.version_no}`)
    versions.value = await listScorerVersions(detail.value.id)
    await loadScorers()
  } catch (error) {
    versionNotice.value = formatEvalError(error)
    versionErrorLines.value = errorDetailLines(error)
    // SCORER_UNCHANGED / SCORER_INVALID：不关闭也不重置任何已保存工作稿与正在编辑的表单内容
  }
}

async function openVersion(version: ScorerVersion): Promise<void> {
  const scorerId = detail.value?.id
  if (!scorerId) return
  versionDrawerVisible.value = true
  versionDetailLoading.value = true
  selectedVersion.value = null
  try {
    selectedVersion.value = await getScorerVersion(scorerId, version.id)
  } catch (error) {
    ElMessage.error(formatEvalError(error))
    versionDrawerVisible.value = false
  } finally {
    versionDetailLoading.value = false
  }
}

onMounted(() => {
  if (!session.can('evaluation:read')) return
  void loadScorers()
})
</script>

<template>
  <div class="scorer-panel">
    <el-row :gutter="16">
      <el-col :span="8">
        <div class="panel-toolbar">
          <strong>评分器列表</strong>
          <div>
            <el-button size="small" @click="loadScorers()">刷新</el-button>
            <el-button v-if="canManage" size="small" type="primary" @click="openCreate">
              新建评分器
            </el-button>
          </div>
        </div>
        <el-table
          v-loading="loadingList"
          :data="scorers"
          size="small"
          border
          highlight-current-row
          @row-click="(row: ScorerListItem) => selectScorer(row.id)"
        >
          <el-table-column prop="code" label="编码" min-width="120" show-overflow-tooltip />
          <el-table-column prop="name" label="名称" min-width="130" show-overflow-tooltip />
          <el-table-column label="类型" width="95">
            <template #default="{ row }">
              <el-tag size="small" :type="row.type === 'RULE' ? 'success' : 'info'">{{ row.type }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="最新版本" width="85" align="center">
            <template #default="{ row }">{{ row.latest_version_no ?? '未生成' }}</template>
          </el-table-column>
        </el-table>
      </el-col>

      <el-col :span="16">
        <template v-if="detail">
          <div class="panel-toolbar">
            <div>
              <strong>{{ detail.name }}</strong>
              <el-tag size="small" class="ml8" :type="detail.type === 'RULE' ? 'success' : 'warning'">
                {{ detail.type }}
              </el-tag>
            </div>
            <div>
              <el-button v-if="canManage" size="small" @click="openEdit">编辑工作稿</el-button>
              <el-button
                v-if="canManage"
                size="small"
                type="success"
                @click="generateVersion"
              >
                生成版本
              </el-button>
            </div>
          </div>
          <el-alert
            v-if="detail.type !== 'RULE'"
            type="warning"
            :closable="false"
            title="切片 1 离线评估运行仅支持 RULE 类型评分器，其它类型版本发起运行会被 422 拒绝。"
            class="mb8"
          />
          <el-alert
            v-if="!canManage"
            type="info"
            :closable="false"
            title="只读模式：缺少 evaluation:scorer:manage，仅可查看评分器与版本内容。"
            class="mb8"
          />
          <el-alert
            v-if="versionNotice"
            type="warning"
            :closable="true"
            :title="versionNotice.split('\n')[0]"
            class="mb8"
            @close="versionNotice = ''"
          >
            <ul class="error-list">
              <li v-for="(line, idx) in versionErrorLines" :key="idx">{{ line }}</li>
            </ul>
          </el-alert>
          <el-descriptions :column="2" size="small" border class="mb8">
            <el-descriptions-item label="编码">{{ detail.code }}</el-descriptions-item>
            <el-descriptions-item label="分数区间">
              {{ detail.min_score }} ~ {{ detail.max_score }}
            </el-descriptions-item>
            <el-descriptions-item label="检查范围" :span="2">
              {{ detail.check_scope.join(', ') }}
            </el-descriptions-item>
            <el-descriptions-item label="提示模板" :span="2">
              {{ detail.prompt_template }}
            </el-descriptions-item>
          </el-descriptions>
          <div class="sub-title">当前工作稿 rules</div>
          <pre class="json-pre-block mb8">{{ JSON.stringify(detail.rules, null, 2) }}</pre>

          <div class="sub-title">已生成版本（{{ versions.length }}）</div>
          <el-table v-loading="detailLoading" :data="versions" size="small" border>
            <el-table-column prop="version_no" label="版本" width="80" />
            <el-table-column prop="type" label="类型" width="110" />
            <el-table-column label="内容哈希" min-width="140">
              <template #default="{ row }">{{ row.content_hash.slice(0, 14) }}</template>
            </el-table-column>
            <el-table-column label="生成时间" min-width="170">
              <template #default="{ row }">{{ formatTime(row.created_at) }}</template>
            </el-table-column>
            <el-table-column label="操作" width="100">
              <template #default="{ row }">
                <el-button link type="primary" size="small" @click="openVersion(row)">
                  查看快照
                </el-button>
              </template>
            </el-table-column>
          </el-table>
        </template>
        <el-empty v-else description="请选择左侧评分器或新建一个评分器" />
      </el-col>
    </el-row>

    <el-drawer
      v-model="formDrawerVisible"
      :title="formMode === 'create' ? '新建评分器' : `编辑评分器：${form.code}`"
      size="64%"
    >
      <div class="drawer-toolbar mb8">
        <el-button size="small" :disabled="!canManage" @click="fillGenericExample">
          填充示例：通用 checks
        </el-button>
        <el-button size="small" :disabled="!canManage" @click="fillXingcaifuExample">
          填充示例：星财富规则
        </el-button>
        <el-button size="small" :disabled="!canManage" @click="toggleRawMode">
          {{ rawMode ? '返回表单编辑' : 'JSON 高级编辑' }}
        </el-button>
      </div>

      <el-form label-width="130px" label-position="left" :disabled="!canManage">
        <el-form-item label="编码 code" required>
          <el-input
            v-model="form.code"
            :disabled="formMode === 'edit' || !canManage"
            placeholder="唯一编码"
          />
        </el-form-item>
        <el-form-item label="名称" required>
          <el-input v-model="form.name" :disabled="!canManage || formMode === 'edit'" />
          <span v-if="formMode === 'edit'" class="name-hint">名称创建后不可修改，可修改下方规则与分数配置</span>
        </el-form-item>
        <el-form-item label="评分器类型" required>
          <el-select v-model="form.type" style="width: 260px">
            <el-option label="RULE（切片 1 离线可执行）" value="RULE" />
            <el-option label="LLM_JUDGE（仅登记资产）" value="LLM_JUDGE" />
            <el-option label="TRAJECTORY（仅登记资产）" value="TRAJECTORY" />
            <el-option label="HUMAN（仅登记资产）" value="HUMAN" />
          </el-select>
        </el-form-item>
        <el-form-item label="分数区间 min/max" required>
          <el-input-number v-model="form.min_score" :min="0" :max="1000" />
          <span class="mx8">~</span>
          <el-input-number v-model="form.max_score" :min="1" :max="1000" />
        </el-form-item>
        <el-form-item label="pass_score（可选）">
          <el-switch v-model="form.pass_score_enabled" />
          <el-input-number
            v-if="form.pass_score_enabled"
            v-model="form.pass_score"
            :min="form.min_score"
            :max="form.max_score"
            class="ml8"
          />
        </el-form-item>
        <el-form-item label="检查范围 check_scope" required>
          <el-input v-model="form.check_scope_text" placeholder="逗号分隔，如 output, trace" />
        </el-form-item>
        <el-form-item label="提示模板" required>
          <el-input v-model="form.prompt_template" type="textarea" :rows="2" />
        </el-form-item>
      </el-form>

      <template v-if="!rawMode">
        <el-divider content-position="left">评分正文来源 output_source</el-divider>
        <el-form label-width="150px" label-position="left" :disabled="!canManage">
          <el-form-item label="来源类型">
            <el-select v-model="form.output.type" style="width: 260px">
              <el-option label="final_output（最终回复）" value="final_output" />
              <el-option label="tool_input（工具入参）" value="tool_input" />
              <el-option label="tool_output（工具出参）" value="tool_output" />
            </el-select>
          </el-form-item>
          <template v-if="form.output.type !== 'final_output'">
            <el-form-item label="工具编码 tool_code" required>
              <el-input
                v-model="form.output.tool_code"
                placeholder="如 research.save_report"
              />
            </el-form-item>
            <el-form-item label="字段点路径 field" required>
              <el-input v-model="form.output.field" placeholder="如 content 或 data.report" />
            </el-form-item>
            <el-form-item label="选取次序 occurrence">
              <el-select v-model="form.output.occurrence" allow-create filterable style="width: 260px">
                <el-option label="last_success（最后一次成功）" value="last_success" />
                <el-option label="first_success（第一次成功）" value="first_success" />
                <el-option label="1（第 1 次）" value="1" />
                <el-option label="2（第 2 次）" value="2" />
              </el-select>
            </el-form-item>
            <el-form-item label="缺失时回落最终回复">
              <el-switch v-model="form.output.fallback_to_final_output" />
            </el-form-item>
          </template>
        </el-form>

        <el-divider content-position="left">
          <span>通用 checks 规则</span>
          <el-switch v-model="form.checks_enabled" :disabled="!canManage" class="ml8" />
        </el-divider>
        <div v-if="form.checks_enabled" class="checks-editor">
          <div v-for="(check, idx) in form.checks" :key="idx" class="check-row mb8">
            <div class="check-row-main">
              <el-input v-model="check.id" placeholder="id（可选）" size="small" style="width: 130px" />
              <el-select v-model="check.type" size="small" style="width: 200px">
                <el-option
                  v-for="opt in CHECK_TYPE_OPTIONS"
                  :key="opt.value"
                  :label="opt.label"
                  :value="opt.value"
                />
              </el-select>
              <template v-if="check.type === 'numeric_compare'">
                <el-select v-model="check.operator" size="small" style="width: 110px">
                  <el-option label="gte ≥" value="gte" />
                  <el-option label="lte ≤" value="lte" />
                  <el-option label="gt >" value="gt" />
                  <el-option label="lt <" value="lt" />
                  <el-option label="eq =" value="eq" />
                  <el-option label="between" value="between" />
                </el-select>
                <el-input
                  v-model="check.valueText"
                  placeholder="数值"
                  size="small"
                  style="width: 100px"
                />
                <el-input
                  v-if="check.operator === 'between'"
                  v-model="check.maxText"
                  placeholder="max"
                  size="small"
                  style="width: 90px"
                />
                <el-input
                  v-model="check.pattern"
                  placeholder="提取正则（可选）"
                  size="small"
                  style="width: 150px"
                />
              </template>
              <el-input
                v-else-if="check.type !== 'non_empty'"
                v-model="check.valueText"
                :placeholder="check.type === 'regex' ? '正则表达式' : '匹配文本/标题'"
                size="small"
                style="flex: 1; min-width: 160px"
              />
              <el-input-number v-model="check.weight" :min="0.1" :step="0.5" size="small" />
              <el-checkbox v-model="check.required" size="small">必过</el-checkbox>
              <el-button
                link
                type="danger"
                size="small"
                :disabled="!canManage"
                @click="form.checks.splice(idx, 1)"
              >
                删除
              </el-button>
            </div>
          </div>
          <el-button
            size="small"
            :disabled="!canManage"
            @click="form.checks.push(newCheck())"
          >
            + 添加 check
          </el-button>
        </div>

        <el-divider content-position="left">
          <span>星财富兼容命名规则</span>
          <el-switch v-model="form.named.enabled" :disabled="!canManage" class="ml8" />
        </el-divider>
        <el-form v-if="form.named.enabled" label-width="180px" label-position="left" :disabled="!canManage">
          <el-form-item label="required_sections">
            <el-input v-model="form.named.required_sections_text" placeholder="章节名（不含 ###），逗号分隔" />
          </el-form-item>
          <el-form-item label="risk_categories">
            <el-input v-model="form.named.risk_categories_text" placeholder="风险类别，逗号分隔" />
          </el-form-item>
          <el-form-item label="disclaimer">
            <el-input v-model="form.named.disclaimer" />
          </el-form-item>
          <el-form-item label="min_tool_calls">
            <el-input-number v-model="form.named.min_tool_calls" :min="0" />
          </el-form-item>
          <el-form-item label="引用与附录约束">
            <el-checkbox v-model="form.named.require_ref_id">require_ref_id</el-checkbox>
            <el-checkbox v-model="form.named.require_source_appendix">require_source_appendix</el-checkbox>
            <el-checkbox v-model="form.named.require_mock_fixture">require_mock_fixture</el-checkbox>
          </el-form-item>
          <el-form-item label="required_skill_codes">
            <el-input v-model="form.named.required_skill_codes_text" placeholder="Skill 编码，逗号分隔" />
          </el-form-item>
          <el-form-item label="key_metrics（JSON 可选）">
            <el-input
              v-model="form.named.key_metrics_text"
              type="textarea"
              :rows="3"
              placeholder='[{"ref_id":"MK-Q-001","label":"最新收盘价","expected_value":"178.40"}]'
            />
          </el-form-item>
        </el-form>
      </template>

      <el-input
        v-else
        v-model="rawRulesText"
        type="textarea"
        :rows="16"
        class="mb8"
        :disabled="!canManage"
      />

      <el-alert v-if="formErrors.length" type="error" :closable="false" class="mt8">
        <template #title>{{ formErrorTitle }}</template>
        <ul class="error-list">
          <li v-for="(line, idx) in formErrors" :key="idx">{{ line }}</li>
        </ul>
      </el-alert>

      <template #footer>
        <el-button @click="formDrawerVisible = false">{{ canManage ? '取消' : '关闭' }}</el-button>
        <el-button
          v-if="canManage"
          type="primary"
          :loading="saving"
          @click="submitForm"
        >
          保存工作稿
        </el-button>
      </template>
    </el-drawer>

    <el-drawer v-model="versionDrawerVisible" title="评分器版本快照" size="50%">
      <div v-loading="versionDetailLoading">
        <template v-if="selectedVersion">
          <el-descriptions :column="2" size="small" border class="mb8">
            <el-descriptions-item label="版本">v{{ selectedVersion.version_no }}</el-descriptions-item>
            <el-descriptions-item label="类型">{{ selectedVersion.type }}</el-descriptions-item>
            <el-descriptions-item label="分数区间">
              {{ selectedVersion.min_score }} ~ {{ selectedVersion.max_score }}
            </el-descriptions-item>
            <el-descriptions-item label="hash">
              {{ selectedVersion.content_hash.slice(0, 16) }}
            </el-descriptions-item>
            <el-descriptions-item label="check_scope" :span="2">
              {{ selectedVersion.check_scope.join(', ') }}
            </el-descriptions-item>
            <el-descriptions-item label="prompt_template" :span="2">
              {{ selectedVersion.prompt_template }}
            </el-descriptions-item>
          </el-descriptions>
          <pre class="json-pre-block">{{ JSON.stringify(selectedVersion.rules, null, 2) }}</pre>
        </template>
      </div>
    </el-drawer>
  </div>
</template>

<style scoped>
.panel-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
  gap: 8px;
}
.ml8 {
  margin-left: 8px;
}
.mx8 {
  margin: 0 8px;
}
.mb8 {
  margin-bottom: 8px;
}
.mt8 {
  margin-top: 8px;
}
.name-hint {
  margin-left: 10px;
  font-size: 12px;
  color: #6b7280;
}
.sub-title {
  font-weight: 600;
  font-size: 13px;
  margin-bottom: 6px;
}
.json-pre-block {
  background: #f8fafc;
  border: 1px solid #e5e7eb;
  border-radius: 4px;
  padding: 10px;
  font-size: 12px;
  max-height: 320px;
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-all;
}
.drawer-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.check-row {
  border: 1px dashed #d1d5db;
  border-radius: 4px;
  padding: 8px;
}
.check-row-main {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}
.error-list {
  margin: 4px 0 0;
  padding-left: 18px;
  word-break: break-word;
}
</style>
