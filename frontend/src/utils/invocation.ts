/**
 * 试调台的输入契约：变量声明直接取自该环境已发布版本的 Prompt 快照，
 * 转换与校验规则与后端 `render_messages` 对齐（类型 / 必填 / 未知键）。
 */
import { toVariable, type PromptVariable } from './prompt'

export interface InvocationVariable extends PromptVariable {
  /** 后端暂不产出描述；声明了才展示，不凭空补字段。 */
  description?: string
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/**
 * 从版本快照读取 `prompt.variables`。
 * 快照在契约里是 `Record<string, unknown>`，形状不符时返回空列表，
 * 由页面降级为「该版本未声明输入」而不是整页报错。
 */
export function variablesFromSnapshot(snapshot: unknown): InvocationVariable[] {
  if (!isRecord(snapshot)) return []
  const prompt = snapshot.prompt
  if (!isRecord(prompt)) return []
  const raw = prompt.variables
  if (!Array.isArray(raw)) return []

  const variables: InvocationVariable[] = []
  for (const item of raw) {
    if (!isRecord(item)) continue
    const variable = toVariable(item)
    if (!variable) continue
    const declaration: InvocationVariable = { ...variable }
    if (typeof item.description === 'string' && item.description.trim() !== '') {
      declaration.description = item.description
    }
    variables.push(declaration)
  }
  return variables
}

/** 表单初值：有默认值就转成文本，布尔转 `true` / `false`，其余留空。 */
export function initialValue(variable: InvocationVariable): string {
  const fallback = variable.default
  if (fallback === undefined || fallback === null) return ''
  if (typeof fallback === 'string') return fallback
  if (typeof fallback === 'number' || typeof fallback === 'boolean') return String(fallback)
  try {
    return JSON.stringify(fallback)
  } catch {
    return String(fallback)
  }
}

export interface InputBuild {
  input: Record<string, unknown>
  errors: Record<string, string>
}

/**
 * 把表单文本收敛成 `invoke` 的 `input`：
 * - 未填的可选变量不下发，交给服务端取默认值或空串；
 * - 类型不符就地拦截，不把必然失败的请求发给服务端。
 */
export function buildInvocationInput(
  variables: InvocationVariable[],
  values: Record<string, string>,
): InputBuild {
  const input: Record<string, unknown> = {}
  const errors: Record<string, string> = {}

  for (const variable of variables) {
    const raw = values[variable.name] ?? ''
    const text = raw.trim()
    if (text === '') {
      if (variable.required) errors[variable.name] = '该变量为必填'
      continue
    }

    if (variable.type === 'number' || variable.type === 'integer') {
      const parsed = Number(text)
      if (!Number.isFinite(parsed)) {
        errors[variable.name] = '需要数字'
        continue
      }
      if (variable.type === 'integer' && !Number.isInteger(parsed)) {
        errors[variable.name] = '需要整数'
        continue
      }
      input[variable.name] = parsed
      continue
    }

    if (variable.type === 'boolean') {
      if (text !== 'true' && text !== 'false') {
        errors[variable.name] = '需要 true 或 false'
        continue
      }
      input[variable.name] = text === 'true'
      continue
    }

    input[variable.name] = raw
  }

  return { input, errors }
}

/** 服务端字段路径形如 `variables.city`，映射回表单键；其他路径返回 null。 */
export function variableFieldName(field: string | undefined): string | null {
  if (!field) return null
  const match = /^variables\.([A-Za-z_][A-Za-z0-9_]*)$/.exec(field)
  return match?.[1] ?? null
}
