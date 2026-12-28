import type { components, paths } from './schema'

/** 由后端 OpenAPI 契约生成的类型别名；后端改字段时这里会立即编译失败。 */
export type Schema<K extends keyof components['schemas']> = components['schemas'][K]
export type Operation<P extends keyof paths, M extends keyof paths[P]> = paths[P][M]
export type JsonBody<Op> = Op extends { content: { 'application/json': infer Body } } ? Body : never
export type RequestBodyOf<Op> = Op extends {
  requestBody: { content: { 'application/json': infer Body } }
}
  ? Body
  : never

export interface ApiErrorDetail {
  field?: string
  reason?: string
  type?: string
  /** 后端定位到具体资源时携带，例如校验失败的 tool_version_id */
  resource_id?: string
  tool_code?: string
  skill_code?: string
}

export class ApiError extends Error {
  constructor(
    readonly code: string,
    message: string,
    readonly status: number,
    readonly details: ApiErrorDetail[] = [],
  ) {
    super(message)
    this.name = 'ApiError'
  }
}

/** 后端错误码 → 用户可读文案。未知错误码回落到后端 message。 */
const ERROR_MESSAGES: Record<string, string> = {
  UNAUTHORIZED: '登录已失效，请重新登录',
  FORBIDDEN: '当前账号没有该操作权限',
  NOT_FOUND: '资源不存在或已被删除',
  VALIDATION_FAILED: '请求参数校验失败',
  RESOURCE_UNAVAILABLE: '依赖资源不可用，请检查模型 / Prompt / 工具状态',
  CONFLICT: '资源已被占用或状态冲突',
  RATE_LIMITED: '请求过于频繁，请稍后重试',
  MODEL_ERROR: '模型调用失败',
  TOOL_ERROR: '工具调用失败',
  SKILL_VERSION_UNCHANGED: '与最新版本没有差异，无需保存新版本',
  DATASET_EXISTS: '数据集编码已存在',
  DATASET_UNCHANGED: '数据集与最新版本没有差异，无需生成新版本',
  DATASET_VERSION_INVALID: '用例划分不满足验收集/调参集约束，请查看冲突明细',
  CASE_EXISTS: '用例 key 已存在',
  CASE_KEY_IMMUTABLE: '用例 key 不可修改',
  SCORER_EXISTS: '评分器编码已存在',
  SCORER_UNCHANGED: '评分器与最新版本没有差异，无需生成新版本',
  SCORER_INVALID: '评分器规则配置不合法，请检查规则明细',
  EVALUATION_SCORER_TYPE_UNSUPPORTED: '切片 1 仅支持 RULE 类型评分器执行离线评估',
  EVALUATION_CANDIDATE_INVALID: '候选配置不完整，请检查 Agent 版本或基准+覆盖配置',
  EVALUATION_CANDIDATE_DUPLICATE: '存在配置完全相同的候选（config_hash 重复）',
  EVALUATION_INPUT_INVALID: '公共参数或用例变量不合法，请检查变量冲突明细',
  EVALUATION_DIFF_INVALID: '候选差异维度不符合约束，可勾选允许多维差异后重试',
  EVALUATION_DATASET_EMPTY: '所选数据集版本没有用例，无法发起评估',
  EVALUATION_RUN_TERMINAL: '运行已到达终态，无法执行该操作',
  EVALUATION_RUN_NOT_TERMINAL: '运行尚未到达终态，暂不能复跑',
  EVALUATION_COMPARE_GROUPS_INSUFFICIENT: '对比至少需要 2 个有效分组（候选或运行）',
  EVALUATION_REVIEW_UNAVAILABLE: '人工评审不在本切片范围内，暂未开放',
  AGENT_NOT_PUBLISHED_IN_PROD: '该 Agent 尚未发布到 PROD，无法上架',
  INTERNAL_ERROR: '服务内部错误，请联系管理员',
  HTTP_ERROR: '请求失败',
}

export function describeError(error: unknown): string {
  if (error instanceof ApiError) {
    const text = ERROR_MESSAGES[error.code] ?? error.message
    const detail = error.details
      .map((item) => [item.field, item.reason].filter(Boolean).join(': '))
      .filter(Boolean)
      .join('；')
    const suffix = detail ? `（${detail}）` : ''
    return `${text}${suffix}`
  }
  return error instanceof Error ? error.message : String(error)
}

const BASE_URL = '/api/v1'

let accessToken: string | null = null

export function setAccessToken(token: string | null): void {
  accessToken = token
  if (token) {
    localStorage.setItem('ap_token', token)
  } else {
    localStorage.removeItem('ap_token')
  }
}

export function getAccessToken(): string | null {
  if (accessToken) return accessToken
  accessToken = localStorage.getItem('ap_token')
  return accessToken
}

export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
  body?: unknown
  query?: Record<string, string | number | boolean | undefined | null>
  signal?: AbortSignal
}

function buildUrl(path: string, query?: RequestOptions['query']): string {
  const url = new URL(`${BASE_URL}${path}`, window.location.origin)
  if (query) {
    for (const [key, value] of Object.entries(query)) {
      if (value !== undefined && value !== null && value !== '') {
        url.searchParams.set(key, String(value))
      }
    }
  }
  return url.pathname + url.search
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  const token = getAccessToken()
  if (token) headers.Authorization = `Bearer ${token}`
  if (options.body !== undefined) headers['Content-Type'] = 'application/json'

  const response = await fetch(buildUrl(path, options.query), {
    method: options.method ?? 'GET',
    headers,
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
    signal: options.signal,
  })

  if (response.status === 204) {
    return undefined as T
  }

  const payload = await response.json().catch(() => null)

  if (!response.ok) {
    const error = (
      payload as {
        error?: {
          code?: string
          message?: string
          details?: ApiErrorDetail[]
        }
      } | null
    )?.error
    throw new ApiError(
      error?.code ?? 'HTTP_ERROR',
      error?.message ?? response.statusText,
      response.status,
      error?.details ?? [],
    )
  }

  return payload as T
}

export const api = {
  get: <T>(path: string, query?: RequestOptions['query']) => request<T>(path, { query }),
  post: <T>(path: string, body?: unknown) => request<T>(path, { method: 'POST', body }),
  put: <T>(path: string, body?: unknown) => request<T>(path, { method: 'PUT', body }),
  patch: <T>(path: string, body?: unknown) => request<T>(path, { method: 'PATCH', body }),
  delete: <T>(path: string) => request<T>(path, { method: 'DELETE' }),
}
