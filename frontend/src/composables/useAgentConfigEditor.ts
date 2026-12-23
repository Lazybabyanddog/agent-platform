import { computed, onUnmounted, ref, type Ref } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'

import { ApiError, describeError } from '@/api/client'
import {
  createAgentVersion,
  listModels,
  listPromptVersions,
  listPrompts,
  listSkillVersions,
  listSkills,
  listToolVersions,
  listTools,
  type AgentVersion,
  type AgentVersionCreateInput,
  type Model,
  type PreviewRequest,
  type SkillStatus,
} from '@/api/endpoints'
import {
  normalizeTemplate,
  pickOverrides,
  pruneToTemplate,
  validateParamValues,
  type ModelParamTemplate,
} from '@/utils/modelParams'

export interface PromptVersionOption {
  value: string
  label: string
  promptCode: string
}

export interface ToolVersionOption {
  value: string
  label: string
  risk: string | null
  granted: boolean
  active: boolean
  toolId: string
  toolCode: string
  versionNo: number
}

export interface SkillToolRefView {
  tool_id: string
  tool_code: string
  tool_version_id: string
  version_no: number
  risk_level: string | null
}

export interface SkillVersionOption {
  value: string
  label: string
  skillId: string
  skillCode: string
  skillName: string
  versionNo: number
  skillStatus: SkillStatus
  granted: boolean
  risk: string | null
  loadMode: string
  tools: SkillToolRefView[]
}

export interface MergedToolView {
  toolId: string
  toolCode: string
  toolVersionId: string
  versionNo: number
  risk: string | null
  sources: string[]
}

export interface ToolConflictView {
  toolId: string
  toolCode: string
  versions: {
    toolVersionId: string
    versionNo: number
    sources: string[]
  }[]
}

export interface SkillProblemView {
  skillVersionId: string
  label: string
  reason: string
}

export interface PromptVariableView {
  name: string
  type?: string
  required?: boolean
  default?: unknown
}

export interface VersionConflict {
  reason: string
  baseVersionNo: number | null
  latestVersionNo: number | null
  diff: unknown
}

interface SnapshotShape {
  model?: { model_id?: string; params?: Record<string, unknown> }
  prompt?: { prompt_version_id?: string; variables?: PromptVariableView[] }
  tools?: {
    tool_version_id?: string
    sources?: string[]
  }[]
  skills?: {
    skill_version_id?: string
    load_mode?: string
  }[]
  policy?: Record<string, unknown>
  runtime_context?: string[]
}

/** 平台当前支持的运行时事实；顺序无关，提交前统一排序去重。 */
export const RUNTIME_CONTEXT_OPTIONS = [
  { value: 'now', label: '当前时间', hint: '服务端渲染时刻的时间戳与星期，按部署时区呈现' },
  { value: 'timezone', label: '时区', hint: '部署环境时区名，用于换算与解释时间' },
] as const

function asNumber(value: unknown, fallback: number): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback
}

function parseSkillTools(raw: unknown): SkillToolRefView[] {
  if (!Array.isArray(raw)) return []
  return raw
    .map((item) => {
      const record = (item ?? {}) as Record<string, unknown>
      return {
        tool_id: typeof record.tool_id === 'string' ? record.tool_id : '',
        tool_code: typeof record.tool_code === 'string' ? record.tool_code : '',
        tool_version_id: typeof record.tool_version_id === 'string' ? record.tool_version_id : '',
        version_no: asNumber(record.version_no, 0),
        risk_level: typeof record.risk_level === 'string' ? record.risk_level : null,
      }
    })
    .filter((item) => Boolean(item.tool_version_id))
}

/**
 * Agent 配置编辑态：保存版本与预览共用同一组引用，基准版本随保存滚动更新。
 * 存在未保存改动时离开路由或关闭页面会先确认。
 */
export function useAgentConfigEditor(agentId: Ref<string>) {
  const modelId = ref('')
  const promptVersionId = ref('')
  const toolVersionIds = ref<string[]>([])
  /** 按挂载顺序保存 Skill 版本标识。 */
  const skillVersionIds = ref<string[]>([])
  /** 只保存需要覆盖模型默认值的参数项；空对象表示全部继承。 */
  const params = ref<Record<string, unknown>>({})
  /** 要注入的运行时事实（now/timezone）；空数组表示不注入。 */
  const runtimeContext = ref<string[]>([])
  const note = ref('')
  const maxSteps = ref(6)
  const timeoutS = ref(30)
  const tokenBudget = ref(8000)
  const sessionTtlH = ref(168)
  const historyTokenLimit = ref(4000)

  const baseVersionId = ref('')
  const baseVersionNo = ref<number | null>(null)
  const baseVersion = ref<AgentVersion | null>(null)
  const initial = ref('')

  const saving = ref(false)
  const conflict = ref<VersionConflict | null>(null)

  const models = ref<Model[]>([])
  const promptOptions = ref<PromptVersionOption[]>([])
  const promptVariables = ref<Record<string, PromptVariableView[]>>({})
  const snapshotVariables = ref<PromptVariableView[]>([])
  const toolOptions = ref<ToolVersionOption[]>([])
  const skillOptions = ref<SkillVersionOption[]>([])
  const catalogLoaded = ref(false)
  const catalogLoading = ref(false)
  const catalogError = ref<string | null>(null)

  /** 预览入参按当前 Prompt 版本声明的变量生成。 */
  const activeVariables = computed<PromptVariableView[]>(
    () => promptVariables.value[promptVersionId.value] ?? snapshotVariables.value,
  )

  /** 当前模型声明的参数模板：决定可填哪些键、范围与默认值。 */
  const activeParamTemplate = computed<ModelParamTemplate>(() => {
    const model = models.value.find((item) => item.id === modelId.value)
    return normalizeTemplate(model?.param_template as Record<string, unknown> | undefined)
  })

  /** 按挂载顺序解析到具体版本选项；目录未加载或已删除的版本不在其中。 */
  const selectedSkillOptions = computed<SkillVersionOption[]>(() =>
    skillVersionIds.value
      .map((id) => skillOptions.value.find((item) => item.value === id))
      .filter((item): item is SkillVersionOption => Boolean(item)),
  )

  /** 阻止保存的 Skill 问题：未授权、已停用、不存在或同一 Skill 重复挂载。 */
  const skillProblems = computed<SkillProblemView[]>(() => {
    const problems: SkillProblemView[] = []
    const seen = new Map<string, number>()
    for (const id of skillVersionIds.value) {
      const option = skillOptions.value.find((item) => item.value === id)
      if (!option) {
        if (catalogLoaded.value) {
          problems.push({
            skillVersionId: id,
            label: id.slice(0, 8),
            reason: 'Skill 版本不存在或已被删除',
          })
        }
        continue
      }
      if (option.skillStatus === 'DISABLED') {
        problems.push({
          skillVersionId: id,
          label: option.label,
          reason: `Skill ${option.skillCode} 已停用`,
        })
      } else if (option.skillStatus !== 'ACTIVE') {
        problems.push({
          skillVersionId: id,
          label: option.label,
          reason: `Skill ${option.skillCode} 尚未启用`,
        })
      }
      if (!option.granted) {
        problems.push({
          skillVersionId: id,
          label: option.label,
          reason: `Skill ${option.skillCode} 未授权给本租户`,
        })
      }
      seen.set(option.skillId, (seen.get(option.skillId) ?? 0) + 1)
    }
    for (const [skillId, count] of seen) {
      if (count <= 1) continue
      for (const id of skillVersionIds.value) {
        const option = skillOptions.value.find((item) => item.value === id)
        if (option && option.skillId === skillId) {
          problems.push({
            skillVersionId: id,
            label: option.label,
            reason: `Skill ${option.skillCode} 只能挂载一个版本`,
          })
        }
      }
    }
    return problems
  })

  /** 显式工具与 Skill 带入工具的合并结果，附来源标记（explicit / skill:<code>）。 */
  const mergedTools = computed<MergedToolView[]>(() => {
    const map = new Map<string, MergedToolView>()
    const order: string[] = []

    function add(
      versionId: string,
      meta: { toolId: string; toolCode: string; versionNo: number; risk: string | null },
      source: string,
    ): void {
      if (!versionId) return
      let entry = map.get(versionId)
      if (!entry) {
        entry = { ...meta, toolVersionId: versionId, sources: [] }
        map.set(versionId, entry)
        order.push(versionId)
      } else {
        if (!entry.toolId && meta.toolId) entry.toolId = meta.toolId
        if (!entry.toolCode && meta.toolCode) entry.toolCode = meta.toolCode
        if (!entry.versionNo && meta.versionNo) entry.versionNo = meta.versionNo
        if (!entry.risk && meta.risk) entry.risk = meta.risk
      }
      if (!entry.sources.includes(source)) entry.sources.push(source)
    }

    for (const id of toolVersionIds.value) {
      const option = toolOptions.value.find((item) => item.value === id)
      add(
        id,
        option
          ? {
              toolId: option.toolId,
              toolCode: option.toolCode,
              versionNo: option.versionNo,
              risk: option.risk,
            }
          : { toolId: '', toolCode: '', versionNo: 0, risk: null },
        'explicit',
      )
    }
    for (const skill of selectedSkillOptions.value) {
      for (const tool of skill.tools) {
        add(
          tool.tool_version_id,
          {
            toolId: tool.tool_id,
            toolCode: tool.tool_code,
            versionNo: tool.version_no,
            risk: tool.risk_level,
          },
          `skill:${skill.skillCode}`,
        )
      }
    }
    return order.map((id) => map.get(id) as MergedToolView)
  })

  /** 同一工具被不同来源以不同版本引入时阻止保存。 */
  const toolConflicts = computed<ToolConflictView[]>(() => {
    const groups = new Map<string, MergedToolView[]>()
    for (const item of mergedTools.value) {
      if (!item.toolId) continue
      const list = groups.get(item.toolId) ?? []
      list.push(item)
      groups.set(item.toolId, list)
    }
    const conflicts: ToolConflictView[] = []
    for (const [toolId, list] of groups) {
      if (new Set(list.map((item) => item.toolVersionId)).size <= 1) continue
      conflicts.push({
        toolId,
        toolCode: list.find((item) => item.toolCode)?.toolCode ?? toolId.slice(0, 8),
        versions: list.map((item) => ({
          toolVersionId: item.toolVersionId,
          versionNo: item.versionNo,
          sources: item.sources,
        })),
      })
    }
    return conflicts
  })

  /** 提交用的声明：排序去重，避免勾选顺序影响 config_hash 与脏检查。 */
  function runtimeDeclaration(): string[] {
    return [...new Set(runtimeContext.value)].filter(Boolean).sort()
  }

  function serialize(): string {
    return JSON.stringify({
      modelId: modelId.value,
      promptVersionId: promptVersionId.value,
      toolVersionIds: [...toolVersionIds.value],
      skillVersionIds: [...skillVersionIds.value],
      params: params.value,
      runtimeContext: runtimeDeclaration(),
      note: note.value,
      maxSteps: maxSteps.value,
      timeoutS: timeoutS.value,
      tokenBudget: tokenBudget.value,
      sessionTtlH: sessionTtlH.value,
      historyTokenLimit: historyTokenLimit.value,
    })
  }

  const dirty = computed(() => initial.value !== '' && serialize() !== initial.value)
  const canSave = computed(
    () =>
      Boolean(modelId.value && promptVersionId.value) &&
      !saving.value &&
      !skillProblems.value.length &&
      !toolConflicts.value.length,
  )

  function loadFromVersion(version: AgentVersion | null): void {
    baseVersion.value = version
    baseVersionId.value = version?.id ?? ''
    baseVersionNo.value = version?.version_no ?? null
    if (!version) {
      initial.value = serialize()
      return
    }
    const snapshot = (version.snapshot ?? {}) as SnapshotShape
    modelId.value = snapshot.model?.model_id ?? ''
    promptVersionId.value = snapshot.prompt?.prompt_version_id ?? ''
    snapshotVariables.value = snapshot.prompt?.variables ?? []
    // 快照 schema 1 没有 sources：历史工具均视为显式选择；schema 2 只回填显式来源的工具。
    toolVersionIds.value = (snapshot.tools ?? [])
      .filter((item) => {
        if (!Array.isArray(item.sources) || item.sources.length === 0) return true
        return item.sources.includes('explicit')
      })
      .map((item) => item.tool_version_id)
      .filter((value): value is string => Boolean(value))
    skillVersionIds.value = (snapshot.skills ?? [])
      .map((item) => item.skill_version_id)
      .filter((value): value is string => Boolean(value))
    // 快照里是全量归一化结果；只回显偏离模板默认值的项，其余留空继承。
    params.value = pickOverrides(
      pruneToTemplate(snapshot.model?.params ?? {}, activeParamTemplate.value),
      activeParamTemplate.value,
    )
    runtimeContext.value = Array.isArray(snapshot.runtime_context)
      ? snapshot.runtime_context.filter((item): item is string => typeof item === 'string')
      : []
    note.value = version.note ?? ''
    const policy = snapshot.policy ?? {}
    maxSteps.value = asNumber(policy.max_steps, 6)
    timeoutS.value = asNumber(policy.timeout_s, 30)
    tokenBudget.value = asNumber(policy.token_budget, 8000)
    sessionTtlH.value = asNumber(policy.session_ttl_h, 168)
    historyTokenLimit.value = asNumber(policy.history_token_limit, 4000)
    initial.value = serialize()
  }

  function reset(): void {
    loadFromVersion(baseVersion.value)
  }

  /** 保存/预览前按当前模型模板校验参数，并把问题按后端字段名抛出。 */
  function paramsObject(): Record<string, unknown> {
    const problem = Object.entries(validateParamValues(activeParamTemplate.value, params.value))[0]
    if (problem) throw new Error(problem[1])
    return { ...params.value }
  }

  /** 切换模型后裁掉新模板未声明的键，避免提交必然失败的残留参数。 */
  function applyModelTemplate(): void {
    params.value = pickOverrides(
      pruneToTemplate(params.value, activeParamTemplate.value),
      activeParamTemplate.value,
    )
  }

  function policyPayload(): Record<string, unknown> {
    return {
      max_steps: maxSteps.value,
      timeout_s: timeoutS.value,
      token_budget: tokenBudget.value,
      session_ttl_h: sessionTtlH.value,
      history_token_limit: historyTokenLimit.value,
    }
  }

  /** 保存与预览共同的引用集合。 */
  function referencePayload(): Pick<
    AgentVersionCreateInput,
    | 'model_id'
    | 'prompt_version_id'
    | 'tool_version_ids'
    | 'skills'
    | 'params'
    | 'policy'
    | 'runtime_context'
  > {
    if (!modelId.value) throw new Error('请选择模型')
    if (!promptVersionId.value) throw new Error('请选择 Prompt 版本')
    if (skillProblems.value.length) {
      const problem = skillProblems.value[0]
      throw new Error(`${problem.label}：${problem.reason}`)
    }
    if (toolConflicts.value.length) {
      const conflict = toolConflicts.value[0]
      throw new Error(`工具 ${conflict.toolCode} 存在版本冲突，请调整显式工具或 Skill 挂载`)
    }
    return {
      model_id: modelId.value,
      prompt_version_id: promptVersionId.value,
      tool_version_ids: [...toolVersionIds.value],
      skills: skillVersionIds.value.map((id) => ({ skill_version_id: id })),
      params: paramsObject(),
      policy: policyPayload(),
      runtime_context: runtimeDeclaration(),
    }
  }

  function toVersionPayload(base?: string | null): AgentVersionCreateInput {
    return {
      ...referencePayload(),
      note: note.value.trim() || null,
      ...(base ? { base_version_id: base } : {}),
    }
  }

  function toPreviewPayload(
    input: Record<string, unknown>,
    options: { env?: PreviewRequest['env']; previewSessionId?: string | null; timeoutS?: number | null } = {},
  ): PreviewRequest {
    return {
      env: options.env ?? 'DEV',
      ...referencePayload(),
      input,
      preview_session_id: options.previewSessionId ?? null,
      timeout_s: options.timeoutS ?? null,
    }
  }

  async function save(options: { ignoreBase?: boolean } = {}): Promise<AgentVersion> {
    saving.value = true
    conflict.value = null
    const declared = runtimeDeclaration()
    try {
      const version = await createAgentVersion(
        agentId.value,
        toVersionPayload(options.ignoreBase ? null : baseVersionId.value),
      )
      loadFromVersion(version)
      // 旧后端会静默忽略未知字段：把「声明没生效」变成可见提示，而不是下一轮执行才发现
      const saved = ((version.snapshot ?? {}) as SnapshotShape).runtime_context ?? []
      const normalized = [...new Set(saved)].sort()
      if (JSON.stringify(normalized) !== JSON.stringify(declared)) {
        ElMessage.warning(
          `运行时上下文声明未生效（已保存版本为 ${normalized.join('、') || '空'}），请确认后端版本是否支持 runtime_context`,
        )
      }
      return version
    } catch (err) {
      if (err instanceof ApiError && err.code === 'AGENT_VERSION_CONFLICT') {
        const detail = (err.details[0] ?? {}) as {
          reason?: string
          base_version_no?: number
          latest_version_no?: number | null
          diff?: unknown
        }
        conflict.value = {
          reason: detail.reason ?? '基准版本已不是最新版本',
          baseVersionNo: detail.base_version_no ?? baseVersionNo.value,
          latestVersionNo: detail.latest_version_no ?? null,
          diff: detail.diff ?? null,
        }
      }
      throw err
    } finally {
      saving.value = false
    }
  }

  async function loadCatalog(): Promise<void> {
    catalogLoading.value = true
    catalogError.value = null
    try {
      const [modelList, prompts, tools, skills] = await Promise.all([
        listModels(),
        listPrompts(),
        listTools(),
        listSkills(),
      ])
      models.value = modelList
      const promptVersions = await Promise.all(
        prompts.map(async (prompt) => ({
          prompt,
          versions: await listPromptVersions(prompt.id),
        })),
      )
      promptOptions.value = promptVersions.flatMap(({ prompt, versions }) =>
        versions.map((version) => {
          promptVariables.value[version.id] = (version.variables ??
            []) as unknown as PromptVariableView[]
          return {
            value: version.id,
            label: `${prompt.code} v${version.version_no}`,
            promptCode: prompt.code,
          }
        }),
      )
      const toolVersions = await Promise.all(
        tools.map(async (tool) => ({ tool, versions: await listToolVersions(tool.id) })),
      )
      toolOptions.value = toolVersions.flatMap(({ tool, versions }) =>
        versions.map((version) => ({
          value: version.id,
          label: `${tool.code} v${version.version_no}`,
          risk: version.risk_level,
          granted: tool.granted,
          active: tool.status === 'ACTIVE',
          toolId: tool.id,
          toolCode: tool.code,
          versionNo: version.version_no,
        })),
      )
      const skillVersions = await Promise.all(
        skills.map(async (skill) => ({ skill, versions: await listSkillVersions(skill.id) })),
      )
      skillOptions.value = skillVersions.flatMap(({ skill, versions }) =>
        versions.map((version) => ({
          value: version.id,
          label: `${skill.code} v${version.version_no}`,
          skillId: skill.id,
          skillCode: skill.code,
          skillName: skill.name,
          versionNo: version.version_no,
          skillStatus: skill.status,
          granted: skill.granted,
          risk: version.risk_level,
          loadMode: version.load_mode,
          tools: parseSkillTools(version.tool_refs),
        })),
      )
      catalogLoaded.value = true
      // 版本可能先于模型列表加载：模板就绪后再补一次“继承默认值”的归一化。
      if (initial.value && !dirty.value) {
        params.value = pickOverrides(params.value, activeParamTemplate.value)
        initial.value = serialize()
      }
    } catch (err) {
      catalogError.value = describeError(err)
    } finally {
      catalogLoading.value = false
    }
  }

  onBeforeRouteLeave(async () => {
    if (!dirty.value) return true
    try {
      await ElMessageBox.confirm('配置有未保存的改动，确定离开吗？', '未保存的改动', {
        type: 'warning',
        confirmButtonText: '离开',
        cancelButtonText: '继续编辑',
      })
      return true
    } catch {
      return false
    }
  })

  function beforeUnload(event: BeforeUnloadEvent): void {
    if (!dirty.value) return
    event.preventDefault()
    event.returnValue = ''
  }

  window.addEventListener('beforeunload', beforeUnload)
  onUnmounted(() => {
    window.removeEventListener('beforeunload', beforeUnload)
  })

  return {
    modelId,
    promptVersionId,
    toolVersionIds,
    skillVersionIds,
    params,
    runtimeContext,
    activeParamTemplate,
    note,
    maxSteps,
    timeoutS,
    tokenBudget,
    sessionTtlH,
    historyTokenLimit,
    baseVersionId,
    baseVersionNo,
    baseVersion,
    saving,
    dirty,
    canSave,
    conflict,
    models,
    promptOptions,
    activeVariables,
    toolOptions,
    skillOptions,
    mergedTools,
    toolConflicts,
    skillProblems,
    catalogLoading,
    catalogError,
    loadFromVersion,
    applyModelTemplate,
    reset,
    save,
    loadCatalog,
    toPreviewPayload,
  }
}
