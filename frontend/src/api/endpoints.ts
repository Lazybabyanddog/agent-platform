/**
 * 与后端 OpenAPI 契约一一对应的调用封装。
 * 所有请求/响应类型都来自 `schema.d.ts`，不手写接口模型。
 */
import { api, type Operation, type RequestBodyOf, type Schema } from './client'

export type Agent = Schema<'AgentResponse'>
export type AgentPage = Schema<'AgentListResponse'>
export type AgentConfigInput = Schema<'AgentConfigRequest'>
export type AgentVersionCreateInput = Schema<'AgentVersionCreateRequest'>
export type SetAgentAvatarBody = Schema<'AgentAvatarRequest'>
export type AgentListingState = Schema<'AgentListingState'>
export type ListingSubject = Schema<'ListingSubject'>
export type ListingSubjectType = ListingSubject['type']
export type AgentListingAccess = Schema<'AgentListingAccessResponse'>
export type PlazaAgent = Schema<'PlazaAgentItem'>
export type PlazaAgentPage = Schema<'PlazaAgentListResponse'>
export type AgentEnvironmentState = Schema<'AgentEnvironmentState'>
export type AgentStatus = Schema<'AgentStatus'>
export type AgentType = Schema<'AgentType'>
export type AgentVersion = Schema<'AgentVersionResponse'>
export type AgentReadiness = Schema<'AgentReadinessResponse'>
export type BindingReadiness = Schema<'BindingReadiness'>
export type AgentRelease = Schema<'AgentReleaseResponse'>
export type AgentPointer = Schema<'AgentPointerResponse'>
export type AgentVersionDiff = Schema<'AgentVersionDiffResponse'>
export type Environment = Schema<'Environment'>
export type InvokeRequest = Schema<'InvokeRequest'>
export type InvokeResponse = Schema<'InvokeResponse'>
export type PreviewRequest = Schema<'PreviewRequest'>
export type PreviewResponse = Schema<'PreviewResponse'>
export type RunKind = Schema<'RunKind'>
export type SessionItem = Schema<'SessionItemResponse'>
export type SessionPage = Schema<'SessionPageResponse'>
export type SessionHistory = Schema<'SessionHistoryResponse'>
export type SessionHistoryTurn = Schema<'SessionHistoryTurnResponse'>
export type SessionHistoryTool = Schema<'SessionHistoryToolResponse'>
export type SessionHistoryMessage = Schema<'SessionHistoryMessageResponse'>
export type RunSummaryItem = Schema<'RunSummaryItemResponse'>
export type RunPage = Schema<'RunPageResponse'>
export type RunMetrics = Schema<'RunMetricsResponse'>
export type RunTrace = Schema<'RunTraceResponse'>
export type TraceEntry = Schema<'TraceEntryResponse'>
export type TraceNode = Schema<'TraceNodeResponse'>
export type RunDetail = Schema<'RunResponse'>
/** 运行状态由后端固定为七种字符串；前端只做展示映射，不做二次推断。 */
export type RunStatus = RunDetail['status']
export type RunTrend = Schema<'RunTrendResponse'>
export type TrendPoint = Schema<'TrendPointResponse'>
export type LoginResponse = Schema<'LoginResponse'>
export type MeResponse = Schema<'MeResponse'>
export type Model = Schema<'ModelResponse'>
export type ModelCreateInput = Schema<'ModelCreateRequest'>
export type ModelUpdateInput = Schema<'ModelUpdateRequest'>
export type Provider = Schema<'ProviderResponse'>
export type ProviderCreateInput = Schema<'ProviderCreateRequest'>
export type ProviderUpdateInput = Schema<'ProviderUpdateRequest'>
export type ModelProbe = Schema<'ProbeResponse'>
export type ProbeRecord = Schema<'ProbeRecordResponse'>
/** 结论取值由后端固定为六种字符串；前端只做展示映射，不做二次推断。 */
export type ProbeVerdict = ModelProbe['verdict']
export type Prompt = Schema<'PromptResponse'>
export type PromptStatus = Schema<'PromptStatus'>
export type PromptVersion = Schema<'PromptVersionResponse'>
export type PromptDiff = Schema<'PromptDiffResponse'>
export type PromptRenderResponse = Schema<'PromptRenderResponse'>
export type Tool = Schema<'ToolResponse'>
export type ToolVersion = Schema<'ToolVersionResponse'>
export type ToolGrant = Schema<'ToolGrantResponse'>
export type ToolExecution = Schema<'ToolExecuteResponse'>
export type ToolCallOverview = Schema<'ToolCallOverviewResponse'>
export type ToolCallItem = Schema<'ToolCallItemResponse'>
export type RiskLevel = Schema<'RiskLevel'>
export type ToolStatus = Schema<'ToolStatus'>
export type ToolType = Schema<'ToolType'>
export type McpProbeVerdict = Schema<'McpProbeVerdict'>
export type McpProbeTool = Schema<'McpProbeToolResponse'>
export type McpProbeResult = Schema<'McpProbeResponse'>
export type McpServer = Schema<'McpServerResponse'>
export type McpServerStatus = Schema<'McpServerStatus'>
export type McpServerCreateInput = Schema<'McpServerCreateRequest'>
export type McpServerUpdateInput = Schema<'McpServerUpdateRequest'>
export type McpServerProbeSummary = Schema<'McpServerProbeSummary'>
export type McpServerProbeResult = Schema<'McpServerProbeResponse'>
export type McpServerTool = Schema<'McpServerToolResponse'>
export type McpImportItem = Schema<'McpImportItemResponse'>
export type Skill = Schema<'SkillResponse'>
export type SkillStatus = Schema<'SkillStatus'>
export type SkillCreateInput = Schema<'SkillCreateRequest'>
export type SkillVersion = Schema<'SkillVersionResponse'>
export type SkillCreateVersionInput = Schema<'SkillVersionCreateRequest'>
export type SkillGrant = Schema<'SkillGrantResponse'>
export type SkillReferenceItem = Schema<'SkillReferenceItemResponse'>
export type SkillReferences = Schema<'SkillReferencesResponse'>
export type SkillVersionDiff = Schema<'SkillVersionDiffResponse'>
export type SkillPreview = Schema<'SkillPreviewResponse'>
export type SkillBinding = Schema<'SkillBinding'>
export type McpImportToolItemInput = Schema<'McpImportToolItem'>

export const ENVIRONMENTS: Environment[] = ['DEV', 'TEST', 'PROD']

type LoginBody = RequestBodyOf<Operation<'/api/v1/auth/login', 'post'>>
type CreateAgentBody = RequestBodyOf<Operation<'/api/v1/agents', 'post'>>
type CopyAgentBody = RequestBodyOf<Operation<'/api/v1/agents/{agent_id}/copy', 'post'>>
type CreateAgentVersionBody = RequestBodyOf<
  Operation<'/api/v1/agents/{agent_id}/versions', 'post'>
>
type PreviewBody = RequestBodyOf<Operation<'/api/v1/agents/{agent_id}/preview', 'post'>>
type InvokeBody = RequestBodyOf<Operation<'/api/v1/agents/{agent_id}/invoke', 'post'>>
type ReleaseBody = RequestBodyOf<Operation<'/api/v1/agents/{agent_id}/releases', 'post'>>
type RollbackBody = RequestBodyOf<Operation<'/api/v1/agents/{agent_id}/rollback', 'post'>>
type CreatePromptBody = RequestBodyOf<Operation<'/api/v1/prompts', 'post'>>
type CreatePromptVersionBody = RequestBodyOf<
  Operation<'/api/v1/prompts/{prompt_id}/versions', 'post'>
>
type RenderPromptBody = RequestBodyOf<
  Operation<'/api/v1/prompt-versions/{version_id}/render', 'post'>
>
type CreateProviderBody = RequestBodyOf<Operation<'/api/v1/model-providers', 'post'>>
type UpdateProviderBody = RequestBodyOf<
  Operation<'/api/v1/model-providers/{provider_id}', 'patch'>
>
type CreateModelBody = RequestBodyOf<Operation<'/api/v1/models', 'post'>>
type UpdateModelBody = RequestBodyOf<Operation<'/api/v1/models/{model_id}', 'patch'>>
type UpdateModelStatusBody = RequestBodyOf<
  Operation<'/api/v1/models/{model_id}/status', 'patch'>
>
type CreateToolBody = RequestBodyOf<Operation<'/api/v1/tools', 'post'>>
type ProbeMcpBody = RequestBodyOf<Operation<'/api/v1/tools/probe-mcp', 'post'>>
type CreateToolVersionBody = RequestBodyOf<Operation<'/api/v1/tools/{tool_id}/versions', 'post'>>
type UpdateToolStatusBody = RequestBodyOf<Operation<'/api/v1/tools/{tool_id}/status', 'patch'>>
type ExecuteToolBody = RequestBodyOf<
  Operation<'/api/v1/tool-versions/{version_id}/execute', 'post'>
>
type CreateMcpServerBody = RequestBodyOf<Operation<'/api/v1/mcp-servers', 'post'>>
type UpdateMcpServerBody = RequestBodyOf<
  Operation<'/api/v1/mcp-servers/{server_id}', 'patch'>
>
type ImportMcpToolsBody = RequestBodyOf<
  Operation<'/api/v1/mcp-servers/{server_id}/import-tools', 'post'>
>
type SubmitRunBody = RequestBodyOf<Operation<'/api/v1/agents/{agent_id}/runs', 'post'>>
type ResumeRunBody = RequestBodyOf<Operation<'/api/v1/runs/{run_id}/resume', 'post'>>
type CreateSkillBody = RequestBodyOf<Operation<'/api/v1/skills', 'post'>>
type CreateSkillVersionBody = RequestBodyOf<
  Operation<'/api/v1/skills/{skill_id}/versions', 'post'>
>
type UpdateSkillStatusBody = RequestBodyOf<
  Operation<'/api/v1/skills/{skill_id}/status', 'patch'>
>

export function login(body: LoginBody): Promise<LoginResponse> {
  return api.post<LoginResponse>('/auth/login', body)
}

export function fetchMe(): Promise<MeResponse> {
  return api.get<MeResponse>('/auth/me')
}

// ---------------------------------------------------------------- 系统管理

export type User = Schema<'UserResponse'>
export type UserRoleBrief = Schema<'RoleBriefResponse'>
export type UserStatus = User['status']
type UserCreateBody = RequestBodyOf<Operation<'/api/v1/users', 'post'>>
type UserUpdateBody = RequestBodyOf<Operation<'/api/v1/users/{user_id}', 'patch'>>
type UserResetPasswordBody = RequestBodyOf<
  Operation<'/api/v1/users/{user_id}/reset-password', 'post'>
>
type UserRolesBody = RequestBodyOf<Operation<'/api/v1/users/{user_id}/roles', 'put'>>

export function listUsers(
  query: { page?: number; page_size?: number; department_id?: string | null } = {},
): Promise<{ items: User[]; total: number }> {
  return api.get('/users', { ...query })
}

export function createUser(body: UserCreateBody): Promise<User> {
  return api.post<User>('/users', body)
}

export function updateUser(userId: string, body: UserUpdateBody): Promise<User> {
  return api.patch<User>(`/users/${userId}`, body)
}

export function resetUserPassword(userId: string, body: UserResetPasswordBody): Promise<void> {
  return api.post<void>(`/users/${userId}/reset-password`, body)
}

export function setUserRoles(userId: string, body: UserRolesBody): Promise<User> {
  return api.put<User>(`/users/${userId}/roles`, body)
}

export type Department = Schema<'DepartmentResponse'>
type DepartmentCreateBody = RequestBodyOf<Operation<'/api/v1/departments', 'post'>>
type DepartmentUpdateBody = RequestBodyOf<Operation<'/api/v1/departments/{department_id}', 'patch'>>

export function listDepartments(): Promise<{ items: Department[]; total: number }> {
  return api.get('/departments')
}

export function createDepartment(body: DepartmentCreateBody): Promise<Department> {
  return api.post<Department>('/departments', body)
}

export function updateDepartment(
  departmentId: string,
  body: DepartmentUpdateBody,
): Promise<Department> {
  return api.patch<Department>(`/departments/${departmentId}`, body)
}

export function deleteDepartment(departmentId: string): Promise<void> {
  return api.delete<void>(`/departments/${departmentId}`)
}

export type Role = Schema<'RoleResponse'>
export type PermissionItem = Schema<'PermissionResponse'>
type RoleCreateBody = RequestBodyOf<Operation<'/api/v1/roles', 'post'>>
type RoleUpdateBody = RequestBodyOf<Operation<'/api/v1/roles/{role_id}', 'patch'>>
type RolePermissionsBody = RequestBodyOf<Operation<'/api/v1/roles/{role_id}/permissions', 'put'>>

export function listPermissions(): Promise<{ items: PermissionItem[]; total: number }> {
  return api.get('/permissions')
}

export function listRoles(): Promise<{ items: Role[]; total: number }> {
  return api.get('/roles')
}

export function createRole(body: RoleCreateBody): Promise<Role> {
  return api.post<Role>('/roles', body)
}

export function updateRole(roleId: string, body: RoleUpdateBody): Promise<Role> {
  return api.patch<Role>(`/roles/${roleId}`, body)
}

export function deleteRole(roleId: string): Promise<void> {
  return api.delete<void>(`/roles/${roleId}`)
}

export function setRolePermissions(
  roleId: string,
  body: RolePermissionsBody,
): Promise<Role> {
  return api.put<Role>(`/roles/${roleId}/permissions`, body)
}

export interface AgentListQuery {
  page?: number
  page_size?: number
  status?: AgentStatus | null
  type?: AgentType | null
  tag?: string | null
  q?: string | null
  listed?: boolean | null
}

/** 服务端分页列表；每项自带 DEV/TEST/PROD 当前生效版本（未发布为 null）。 */
export function listAgents(query: AgentListQuery = {}): Promise<AgentPage> {
  return api.get<AgentPage>('/agents', { ...query })
}

/** 广场卡片：按 PROD 指针读取版本，并只返回当前成员可见的已上架 Agent。 */
export function listPlazaAgents(
  query: { page?: number; page_size?: number } = {},
): Promise<PlazaAgentPage> {
  return api.get<PlazaAgentPage>('/plaza/agents', { ...query })
}

export function setAgentAvatar(agentId: string, body: SetAgentAvatarBody): Promise<Agent> {
  return api.put<Agent>(`/agents/${agentId}/avatar`, body)
}

export function setAgentListing(agentId: string, body: { listed: boolean }): Promise<AgentListingState> {
  return api.post<AgentListingState>(`/agents/${agentId}/listing`, body)
}

export function getAgentListingAccess(agentId: string): Promise<AgentListingAccess> {
  return api.get<AgentListingAccess>(`/agents/${agentId}/listing/access`)
}

export function setAgentListingAccess(
  agentId: string,
  subjects: ListingSubject[],
): Promise<AgentListingAccess> {
  return api.post<AgentListingAccess>(`/agents/${agentId}/listing/access`, { subjects })
}

export function createAgent(body: CreateAgentBody): Promise<Agent> {
  return api.post<Agent>('/agents', body)
}

export function copyAgent(agentId: string, body: CopyAgentBody): Promise<Agent> {
  return api.post<Agent>(`/agents/${agentId}/copy`, body)
}

export function deleteAgent(agentId: string): Promise<void> {
  return api.delete<void>(`/agents/${agentId}`)
}

export function activateAgent(agentId: string): Promise<Agent> {
  return api.post<Agent>(`/agents/${agentId}/activate`)
}

export function deactivateAgent(agentId: string): Promise<Agent> {
  return api.post<Agent>(`/agents/${agentId}/deactivate`)
}

export function archiveAgent(agentId: string): Promise<Agent> {
  return api.post<Agent>(`/agents/${agentId}/archive`)
}

export function getAgent(agentId: string): Promise<Agent> {
  return api.get<Agent>(`/agents/${agentId}`)
}

export function listAgentVersions(agentId: string): Promise<AgentVersion[]> {
  return api.get<AgentVersion[]>(`/agents/${agentId}/versions`)
}

export function createAgentVersion(
  agentId: string,
  body: CreateAgentVersionBody,
): Promise<AgentVersion> {
  return api.post<AgentVersion>(`/agents/${agentId}/versions`, body)
}

/** 发布前体检：逐个绑定给出可用性，附最近同 config_hash 的预览摘要；只读。 */
export function getAgentVersionReadiness(
  agentId: string,
  versionId: string,
): Promise<AgentReadiness> {
  return api.get<AgentReadiness>(`/agents/${agentId}/versions/${versionId}/readiness`)
}

/** 预览：按引用即时装配执行，不产生版本、不改指针；`preview_session_id` 串联多轮。 */
export function previewAgent(agentId: string, body: PreviewBody): Promise<PreviewResponse> {
  return api.post<PreviewResponse>(`/agents/${agentId}/preview`, body)
}

export function getAgentVersion(versionId: string): Promise<AgentVersion> {
  return api.get<AgentVersion>(`/agent-versions/${versionId}`)
}

export function diffAgentVersions(
  baseVersionId: string,
  targetVersionId: string,
): Promise<AgentVersionDiff> {
  return api.get<AgentVersionDiff>('/agent-versions/diff', {
    base_version_id: baseVersionId,
    target_version_id: targetVersionId,
  })
}

export function listReleases(agentId: string, env?: Environment): Promise<AgentRelease[]> {
  return api.get<AgentRelease[]>(`/agents/${agentId}/releases`, { env })
}

export function getPointer(agentId: string, env: Environment): Promise<AgentPointer> {
  return api.get<AgentPointer>(`/agents/${agentId}/pointers/${env}`)
}

export function publishRelease(agentId: string, body: ReleaseBody): Promise<AgentRelease> {
  return api.post<AgentRelease>(`/agents/${agentId}/releases`, body)
}

export function rollbackRelease(agentId: string, body: RollbackBody): Promise<AgentRelease> {
  return api.post<AgentRelease>(`/agents/${agentId}/rollback`, body)
}

export function invokeAgent(agentId: string, body: InvokeBody): Promise<InvokeResponse> {
  return api.post<InvokeResponse>(`/agents/${agentId}/invoke`, body)
}

export interface SessionListQuery {
  agent_id: string
  kind?: RunKind | null
  env?: Environment | null
  start?: string | null
  end?: string | null
  /** 默认 true：只列出本人创建（或未记录创建者）的会话；false 可见其他用户的会话。 */
  mine_only?: boolean
  /** 默认 true：过期会话仍返回并标记 `expired=true`。 */
  include_expired?: boolean
  page?: number
  page_size?: number
}

/** 会话列表：按 Agent 与活跃时间范围分页，含标题、轮数、归属与过期标记。 */
export function listSessions(query: SessionListQuery): Promise<SessionPage> {
  return api.get<SessionPage>('/sessions', { ...query })
}

/** 会话历史：只读回放服务端归一化的轮次，不产生运行。 */
export function getSessionHistory(
  sessionId: string,
  turnsLimit?: number,
): Promise<SessionHistory> {
  return api.get<SessionHistory>(`/sessions/${sessionId}/history`, {
    turns_limit: turnsLimit,
  })
}

/**
 * 删除会话：返回即从列表与历史中消失，会话标识随即释放；
 * 会话内容由后台进程异步回收，不可恢复。执行中的会话返回 409 `SESSION_BUSY`。
 */
export function deleteSession(sessionId: string): Promise<void> {
  return api.delete<void>(`/sessions/${sessionId}`)
}

export interface RunListQuery {
  agent_id?: string | null
  kind?: RunKind | null
  status?: RunStatus | null
  start?: string | null
  end?: string | null
  /** 运行标识片段：服务端按 uuid 文本包含匹配，去掉连字符也能命中 */
  q?: string | null
  /** 默认 false；为 true 时排除离线评估派发的执行运行 */
  exclude_evaluation?: boolean
  page?: number
  page_size?: number
}

/** 运行列表：按开始时间倒序分页；默认包含全部种类，可用 `kind` 只看正式或预览运行。 */
export function listRuns(query: RunListQuery = {}): Promise<RunPage> {
  return api.get<RunPage>('/runs', { ...query })
}

/** 运行详情：状态、起止时间、成功输出或失败原因。 */
export function getRun(runId: string): Promise<RunDetail> {
  return api.get<RunDetail>(`/runs/${runId}`)
}

/** 异步受理：固定发布快照并返回 run id，执行在后台进行。 */
export function submitRun(agentId: string, body: SubmitRunBody): Promise<RunDetail> {
  return api.post<RunDetail>(`/agents/${agentId}/runs`, body)
}

/** 取消：待执行/排队/等待立即进入取消终态，执行中由 Worker 在协作点停下。 */
export function cancelRun(runId: string): Promise<RunDetail> {
  return api.post<RunDetail>(`/runs/${runId}/cancel`)
}

/** 恢复等待人工输入的任务；`resume_value` 原样交给暂停点。 */
export function resumeRun(runId: string, body: ResumeRunBody): Promise<RunDetail> {
  return api.post<RunDetail>(`/runs/${runId}/resume`, body)
}

export interface RunMetricsQuery {
  agent_id?: string | null
  start?: string | null
  end?: string | null
  kind?: RunKind | null
  include_preview?: boolean
}

/** 指标默认只统计正式运行（kind=INVOKE）；`include_preview` 或 `kind=PREVIEW` 可显式纳入。 */
export function getRunMetrics(query: RunMetricsQuery = {}): Promise<RunMetrics> {
  return api.get<RunMetrics>('/metrics/runs', { ...query })
}

export interface RunTrendQuery {
  start: string
  end: string
  agent_id?: string | null
}

/** 趋势读小时预聚合桶：Token、成功率与耗时分位按桶返回，空桶补零。 */
export function getRunTrend(query: RunTrendQuery): Promise<RunTrend> {
  return api.get<RunTrend>('/metrics/runs/trend', { ...query })
}

export type RunOverview = Schema<'RunOverviewResponse'>
export type RunOverviewError = Schema<'ErrorCountItem'>

export interface RunOverviewQuery {
  start: string
  end: string
  agent_id?: string | null
}

/**
 * 窗口级概览：运行统计、状态分布、模型调用与 Token、错误分类一次返回。
 * 成功率以终态运行为分母，`total` 才是含在途的全部运行量。
 */
export function getRunOverview(query: RunOverviewQuery): Promise<RunOverview> {
  return api.get<RunOverview>('/metrics/overview', { ...query })
}

export function getRunTrace(runId: string): Promise<RunTrace> {
  return api.get<RunTrace>(`/runs/${runId}/trace`)
}

export type WorkerInstance = Schema<'WorkerInstanceResponse'>
export type WorkerSummary = Schema<'WorkerSummaryResponse'>
export type WorkerList = Schema<'WorkerListResponse'>

/** Worker 池清单：平台级数据，需要 worker:manage 权限点（服务端校验）。 */
export function listWorkers(): Promise<WorkerList> {
  return api.get<WorkerList>('/workers')
}

export function listModels(): Promise<Model[]> {
  return api.get<Model[]>('/models')
}

export function createModel(body: CreateModelBody): Promise<Model> {
  return api.post<Model>('/models', body)
}

export function updateModel(modelId: string, body: UpdateModelBody): Promise<Model> {
  return api.patch<Model>(`/models/${modelId}`, body)
}

export type ModelStatusValue = Schema<'ModelStatus'>

export function updateModelStatus(
  modelId: string,
  body: UpdateModelStatusBody,
): Promise<Model> {
  return api.patch<Model>(`/models/${modelId}/status`, body)
}

export function listProviders(): Promise<Provider[]> {
  return api.get<Provider[]>('/model-providers')
}

export function createProvider(body: CreateProviderBody): Promise<Provider> {
  return api.post<Provider>('/model-providers', body)
}

export function updateProvider(
  providerId: string,
  body: UpdateProviderBody,
): Promise<Provider> {
  return api.patch<Provider>(`/model-providers/${providerId}`, body)
}

/** 供应商级探测：只验证可达与凭据有效，不比对具体模型。 */
export function probeProvider(providerId: string): Promise<ModelProbe> {
  return api.post<ModelProbe>(`/model-providers/${providerId}/probe`)
}

export function listProviderProbes(providerId: string, limit = 20): Promise<ProbeRecord[]> {
  return api.get<ProbeRecord[]>(`/model-providers/${providerId}/probes`, { limit })
}

export function probeModel(modelId: string): Promise<ModelProbe> {
  return api.post<ModelProbe>(`/models/${modelId}/probe`)
}

export function listModelProbes(modelId: string, limit = 20): Promise<ProbeRecord[]> {
  return api.get<ProbeRecord[]>(`/models/${modelId}/probes`, { limit })
}

export function listPrompts(): Promise<Prompt[]> {
  return api.get<Prompt[]>('/prompts')
}

export function getPrompt(promptId: string): Promise<Prompt> {
  return api.get<Prompt>(`/prompts/${promptId}`)
}

export function createPrompt(body: CreatePromptBody): Promise<Prompt> {
  return api.post<Prompt>('/prompts', body)
}

/** 删除 Prompt 及其全部版本；仍被 Agent 版本引用时后端返回 409 `PROMPT_IN_USE`。 */
export function deletePrompt(promptId: string): Promise<void> {
  return api.delete<void>(`/prompts/${promptId}`)
}

export function listPromptVersions(promptId: string): Promise<PromptVersion[]> {
  return api.get<PromptVersion[]>(`/prompts/${promptId}/versions`)
}

export function createPromptVersion(
  promptId: string,
  body: CreatePromptVersionBody,
): Promise<PromptVersion> {
  return api.post<PromptVersion>(`/prompts/${promptId}/versions`, body)
}

export function getPromptVersion(versionId: string): Promise<PromptVersion> {
  return api.get<PromptVersion>(`/prompt-versions/${versionId}`)
}

/** Prompt 的 diff 查询参数是 `base` / `target`（与 Agent 版本 diff 的 `base_version_id` 不同）。 */
export function diffPromptVersions(
  baseVersionId: string,
  targetVersionId: string,
): Promise<PromptDiff> {
  return api.get<PromptDiff>('/prompt-versions/diff', {
    base: baseVersionId,
    target: targetVersionId,
  })
}

export function renderPromptVersion(
  versionId: string,
  body: RenderPromptBody,
): Promise<PromptRenderResponse> {
  return api.post<PromptRenderResponse>(`/prompt-versions/${versionId}/render`, body)
}

export function listTools(): Promise<Tool[]> {
  return api.get<Tool[]>('/tools')
}

export function getTool(toolId: string): Promise<Tool> {
  return api.get<Tool>(`/tools/${toolId}`)
}

export function createTool(body: CreateToolBody): Promise<Tool> {
  return api.post<Tool>('/tools', body)
}

/**
 * 删除工具：标记墓碑，列表与详情立即不可见、编码可复用、不可恢复；
 * 版本、授权、历史调用与审计事件仍保留，可按原工具标识查询。
 */
export function deleteTool(toolId: string): Promise<void> {
  return api.delete<void>(`/tools/${toolId}`)
}

export function updateToolStatus(toolId: string, body: UpdateToolStatusBody): Promise<Tool> {
  return api.patch<Tool>(`/tools/${toolId}/status`, body)
}

/** 探测只读：连远端取工具清单，用于注册前填充契约；不创建工具也不出版本。 */
export function probeMcpTool(body: ProbeMcpBody): Promise<McpProbeResult> {
  return api.post<McpProbeResult>('/tools/probe-mcp', body)
}

export function listToolVersions(toolId: string): Promise<ToolVersion[]> {
  return api.get<ToolVersion[]>(`/tools/${toolId}/versions`)
}

export function addToolVersion(
  toolId: string,
  body: CreateToolVersionBody,
): Promise<ToolVersion> {
  return api.post<ToolVersion>(`/tools/${toolId}/versions`, body)
}

export function getToolGrant(toolId: string): Promise<ToolGrant> {
  return api.get<ToolGrant>(`/tools/${toolId}/grant`)
}

export function grantTool(toolId: string): Promise<void> {
  return api.post<void>(`/tools/${toolId}/grant`)
}

export function revokeTool(toolId: string): Promise<void> {
  return api.delete<void>(`/tools/${toolId}/grant`)
}

export function executeToolVersion(
  versionId: string,
  body: ExecuteToolBody,
): Promise<ToolExecution> {
  return api.post<ToolExecution>(`/tool-versions/${versionId}/execute`, body)
}

export function listMcpServers(): Promise<McpServer[]> {
  return api.get<McpServer[]>('/mcp-servers')
}

export function getMcpServer(serverId: string): Promise<McpServer> {
  return api.get<McpServer>(`/mcp-servers/${serverId}`)
}

/** 登记接入点：只表达「连到哪里、怎么连」，不是执行期的连接来源。 */
export function createMcpServer(body: CreateMcpServerBody): Promise<McpServer> {
  return api.post<McpServer>('/mcp-servers', body)
}

/** 改地址不会改动已导入工具的版本；漂移以 `url_drift` 提示。 */
export function updateMcpServer(
  serverId: string,
  body: UpdateMcpServerBody,
): Promise<McpServer> {
  return api.patch<McpServer>(`/mcp-servers/${serverId}`, body)
}

/** 删除接入点：墓碑，`code` 随之释放；探活记录与已导入工具保留。 */
export function deleteMcpServer(serverId: string): Promise<void> {
  return api.delete<void>(`/mcp-servers/${serverId}`)
}

/** 探活：连远端取清单并留一条只追加的结论；不建工具、不改接入点状态。 */
export function probeMcpServer(serverId: string): Promise<McpServerProbeResult> {
  return api.post<McpServerProbeResult>(`/mcp-servers/${serverId}/probe`)
}

/**
 * 批量导入：请求体只给 `remote_name` / `code` / `risk_level`，Schema 由服务端现取；
 * 单批上限 50（超限整批 422）；逐条返回 `created` / `skipped` / `failed`。
 */
export function importMcpTools(
  serverId: string,
  body: ImportMcpToolsBody,
): Promise<McpImportItem[]> {
  return api.post<McpImportItem[]>(`/mcp-servers/${serverId}/import-tools`, body)
}

/** 由该接入点导入的工具；`url_drift` 表示最新版本地址已与接入点不一致。 */
export function listMcpServerTools(serverId: string): Promise<McpServerTool[]> {
  return api.get<McpServerTool[]>(`/mcp-servers/${serverId}/tools`)
}

export interface ToolCallQuery {
  start?: string
  end?: string
  tool_version_id?: string
  limit?: number
}

export function listToolCalls(
  toolId: string,
  query: ToolCallQuery = {},
): Promise<ToolCallOverview> {
  return api.get<ToolCallOverview>('/tool-calls', { tool_id: toolId, ...query })
}

export type Secret = Schema<'SecretResponse'>
/** 凭据用途：模型供应商密钥与工具（含 MCP）密钥不可混用。 */
export type SecretCategory = Schema<'SecretCategory'>
export type SecretCreateInput = Schema<'SecretCreateRequest'>
export type SecretUpdateInput = Schema<'SecretUpdateRequest'>
export type SecretRotateInput = Schema<'SecretRotateRequest'>
/** 凭据引用反查结果：供应商与工具版本清单（含是否最新版本）。 */
export type SecretUsage = Schema<'SecretUsageResponse'>

export interface SecretPage {
  items: Secret[]
  total: number
}

/** 列表：`category` 为空时返回全部用途（含历史未分类凭据）。 */
export function listSecrets(category?: SecretCategory | null): Promise<SecretPage> {
  return api.get<SecretPage>('/secrets', { category })
}

/** 新建：`code` 与 `name` 均唯一，重复时返回 409，不会静默升级版本。 */
export function createSecret(body: SecretCreateInput): Promise<Secret> {
  return api.post<Secret>('/secrets', body)
}

/** 轮换：引用 ID 不变，密文与 `key_version` 更新，引用方下次调用即生效。 */
export function rotateSecret(secretId: string, body: SecretRotateInput): Promise<Secret> {
  return api.post<Secret>(`/secrets/${secretId}/rotate`, body)
}

/** 改名称或用途：改分类时若存在不兼容引用会被服务端拒绝。 */
export function updateSecret(
  reference: string,
  body: SecretUpdateInput,
): Promise<Secret> {
  return api.patch<Secret>(`/secrets/${reference}`, body)
}

/** 引用反查：谁在用这条凭据，改分类 / 停用前先看影响面。 */
export function getSecretUsages(reference: string): Promise<SecretUsage> {
  return api.get<SecretUsage>(`/secrets/${reference}/usages`)
}

/** 软停用：引用该凭据的调用会因凭据不可用而失败，记录本身保留。 */
export function disableSecret(secretId: string): Promise<void> {
  return api.delete<void>(`/secrets/${secretId}`)
}

export function listSkills(): Promise<Skill[]> {
  return api.get<Skill[]>('/skills')
}

export function createSkill(body: CreateSkillBody): Promise<Skill> {
  return api.post<Skill>('/skills', body)
}

export function getSkill(skillId: string): Promise<Skill> {
  return api.get<Skill>(`/skills/${skillId}`)
}

export function updateSkillStatus(
  skillId: string,
  body: UpdateSkillStatusBody,
): Promise<Skill> {
  return api.patch<Skill>(`/skills/${skillId}/status`, body)
}

export function listSkillVersions(skillId: string): Promise<SkillVersion[]> {
  return api.get<SkillVersion[]>(`/skills/${skillId}/versions`)
}

export function addSkillVersion(
  skillId: string,
  body: CreateSkillVersionBody,
): Promise<SkillVersion> {
  return api.post<SkillVersion>(`/skills/${skillId}/versions`, body)
}

export function getSkillVersion(versionId: string): Promise<SkillVersion> {
  return api.get<SkillVersion>(`/skill-versions/${versionId}`)
}

/** Skill 版本 diff 查询参数是 `base` / `target`。 */
export function diffSkillVersions(
  baseVersionId: string,
  targetVersionId: string,
): Promise<SkillVersionDiff> {
  return api.get<SkillVersionDiff>('/skill-versions/diff', {
    base: baseVersionId,
    target: targetVersionId,
  })
}

/** 注入预览：只读，不发起执行、不产生运行记录。 */
export function previewSkillVersion(
  skillId: string,
  versionId: string,
): Promise<SkillPreview> {
  return api.post<SkillPreview>(`/skills/${skillId}/versions/${versionId}/preview`)
}

export function getSkillGrant(skillId: string): Promise<SkillGrant> {
  return api.get<SkillGrant>(`/skills/${skillId}/grant`)
}

export function grantSkill(skillId: string): Promise<void> {
  return api.post<void>(`/skills/${skillId}/grant`)
}

export function revokeSkill(skillId: string): Promise<void> {
  return api.delete<void>(`/skills/${skillId}/grant`)
}

export function listSkillReferences(
  skillId: string,
  versionId?: string | null,
): Promise<SkillReferences> {
  return api.get<SkillReferences>(`/skills/${skillId}/references`, {
    version_id: versionId,
  })
}

/* ------------------------------ 评估中心（离线评估切片 1） ------------------------------ */

export type Dataset = Schema<'DatasetResponse'>
export type DatasetCase = Schema<'CaseResponse'>
export type DatasetCaseInput = Schema<'CaseRequest'>
export type DatasetCaseVersion = Schema<'CaseVersionResponse'>
export type DatasetVersion = Schema<'DatasetVersionResponse'>
export type DatasetVersionDetail = Schema<'VersionDetailResponse'>
export type Partition = DatasetCaseInput['partitions'][number]

export type Scorer = Schema<'ScorerResponse'>
export type ScorerListItem = Schema<'ScorerListItemResponse'>
export type ScorerType = Schema<'ScorerType'>
export type ScorerCreateInput = RequestBodyOf<Operation<'/api/v1/evaluation/scorers', 'post'>>
export type ScorerEditInput = RequestBodyOf<
  Operation<'/api/v1/evaluation/scorers/{scorer_id}', 'patch'>
>
export type ScorerVersion = Schema<'ScorerVersionResponse'>

export type EvalRun = Schema<'EvalRunResponse'>
export type EvalRunStatus = Schema<'EvalRunStatus'>
export type EvalRunCreateInput = RequestBodyOf<Operation<'/api/v1/evaluation/runs', 'post'>>
export type EvalCandidateInput = Schema<'CandidateRequest'>
export type EvalCandidateSummary = Schema<'CandidateSummaryResponse'>
export type UnitResult = Schema<'UnitResultResponse'>
export type UnitStatus = Schema<'UnitStatus'>
export type UnitProgress = Schema<'UnitProgressResponse'>
export type EvalReport = Schema<'EvalReportResponse'>
export type ReportMetricBlock = Schema<'ReportMetricBlock'>
export type ReportFailureItem = Schema<'ReportFailureItem'>
export type ReportCompareInput = RequestBodyOf<
  Operation<'/api/v1/evaluation/reports/compare', 'post'>
>
export type ReportCompareResult = Schema<'ReportCompareResponse'>

export function listDatasets(): Promise<Dataset[]> {
  return api.get<Dataset[]>('/evaluation/datasets')
}

export function createDataset(body: Schema<'DatasetRequest'>): Promise<Dataset> {
  return api.post<Dataset>('/evaluation/datasets', body)
}

export function listCases(datasetId: string): Promise<DatasetCase[]> {
  return api.get<DatasetCase[]>(`/evaluation/datasets/${datasetId}/cases`)
}

export function createCase(
  datasetId: string,
  body: DatasetCaseInput,
): Promise<DatasetCase> {
  return api.post<DatasetCase>(`/evaluation/datasets/${datasetId}/cases`, body)
}

export function updateCase(
  datasetId: string,
  caseId: string,
  body: DatasetCaseInput,
): Promise<DatasetCase> {
  return api.put<DatasetCase>(`/evaluation/datasets/${datasetId}/cases/${caseId}`, body)
}

export function listDatasetVersions(datasetId: string): Promise<DatasetVersion[]> {
  return api.get<DatasetVersion[]>(`/evaluation/datasets/${datasetId}/versions`)
}

export function createDatasetVersion(datasetId: string): Promise<DatasetVersion> {
  return api.post<DatasetVersion>(`/evaluation/datasets/${datasetId}/versions`)
}

export function getDatasetVersion(
  datasetId: string,
  versionId: string,
): Promise<DatasetVersionDetail> {
  return api.get<DatasetVersionDetail>(
    `/evaluation/datasets/${datasetId}/versions/${versionId}`,
  )
}

export function listScorers(): Promise<ScorerListItem[]> {
  return api.get<ScorerListItem[]>('/evaluation/scorers')
}

export function createScorer(body: ScorerCreateInput): Promise<Scorer> {
  return api.post<Scorer>('/evaluation/scorers', body)
}

export function getScorer(scorerId: string): Promise<Scorer> {
  return api.get<Scorer>(`/evaluation/scorers/${scorerId}`)
}

export function updateScorer(
  scorerId: string,
  body: ScorerEditInput,
): Promise<Scorer> {
  return api.patch<Scorer>(`/evaluation/scorers/${scorerId}`, body)
}

export function listScorerVersions(scorerId: string): Promise<ScorerVersion[]> {
  return api.get<ScorerVersion[]>(`/evaluation/scorers/${scorerId}/versions`)
}

export function createScorerVersion(scorerId: string): Promise<ScorerVersion> {
  return api.post<ScorerVersion>(`/evaluation/scorers/${scorerId}/versions`)
}

export function getScorerVersion(
  scorerId: string,
  versionId: string,
): Promise<ScorerVersion> {
  return api.get<ScorerVersion>(
    `/evaluation/scorers/${scorerId}/versions/${versionId}`,
  )
}

export function createEvaluationRun(body: EvalRunCreateInput): Promise<EvalRun> {
  return api.post<EvalRun>('/evaluation/runs', body)
}

export function listEvaluationRuns(
  query: { status?: EvalRunStatus; limit?: number; offset?: number } = {},
): Promise<EvalRun[]> {
  return api.get<EvalRun[]>('/evaluation/runs', { ...query })
}

export function getEvaluationRun(runId: string): Promise<EvalRun> {
  return api.get<EvalRun>(`/evaluation/runs/${runId}`)
}

export function listEvaluationUnits(
  runId: string,
  query: {
    candidate_id?: string
    case_key?: string
    status?: UnitStatus
    failure_category?: string
  } = {},
): Promise<UnitResult[]> {
  return api.get<UnitResult[]>(`/evaluation/runs/${runId}/units`, { ...query })
}

export function cancelEvaluationRun(runId: string): Promise<EvalRun> {
  return api.post<EvalRun>(`/evaluation/runs/${runId}/cancel`)
}

export function rerunEvaluationRun(runId: string): Promise<EvalRun> {
  return api.post<EvalRun>(`/evaluation/runs/${runId}/rerun`)
}

export function getEvaluationReport(
  runId: string,
  snapshot = false,
): Promise<EvalReport> {
  return api.get<EvalReport>(`/evaluation/runs/${runId}/report`, {
    snapshot: snapshot ? true : undefined,
  })
}

export function compareEvaluationReports(
  body: ReportCompareInput,
): Promise<ReportCompareResult> {
  return api.post<ReportCompareResult>('/evaluation/reports/compare', body)
}
