import { defineStore } from 'pinia'
import { ref } from 'vue'

import { getAccessToken, setAccessToken } from '@/api/client'
import { fetchMe, login as loginRequest, type LoginResponse } from '@/api/endpoints'

const STORAGE_KEY = 'ap_session'

interface PersistedSession {
  actorId: string
  displayName: string
  permissions: string[]
  roles: string[]
}

function readPersisted(): PersistedSession | null {
  const raw = localStorage.getItem(STORAGE_KEY)
  if (!raw) return null
  try {
    const parsed = JSON.parse(raw) as Partial<PersistedSession>
    if (!parsed.actorId || !parsed.displayName) return null
    return {
      actorId: parsed.actorId,
      displayName: parsed.displayName,
      permissions: parsed.permissions ?? [],
      roles: parsed.roles ?? [],
    }
  } catch {
    return null
  }
}

const persisted = readPersisted()

export const useSessionStore = defineStore('session', () => {
  const token = ref<string | null>(getAccessToken())
  const actorId = ref<string>(persisted?.actorId ?? '')
  const displayName = ref<string>(persisted?.displayName ?? '')
  const permissions = ref<string[]>(persisted?.permissions ?? [])
  /** 角色仅用于展示；所有接口可见性都按权限点判断。 */
  const roles = ref<string[]>(persisted?.roles ?? [])

  function persist(): void {
    if (!token.value || !actorId.value) {
      localStorage.removeItem(STORAGE_KEY)
      return
    }
    localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        actorId: actorId.value,
        displayName: displayName.value,
        permissions: permissions.value,
        roles: roles.value,
      } satisfies PersistedSession),
    )
  }

  function apply(result: LoginResponse): void {
    token.value = result.access_token
    actorId.value = result.actor_id
    displayName.value = result.display_name
    permissions.value = result.permissions
    roles.value = result.roles ?? []
    setAccessToken(result.access_token)
    persist()
  }

  async function signIn(body: { email: string; password: string }): Promise<void> {
    apply(await loginRequest(body))
  }

  async function restore(): Promise<void> {
    if (!token.value) return
    try {
      const me = await fetchMe()
      actorId.value = me.actor_id
      displayName.value = me.display_name ?? displayName.value
      permissions.value = me.permissions
      roles.value = me.roles ?? []
      persist()
    } catch {
      signOut()
    }
  }

  function signOut(): void {
    token.value = null
    actorId.value = ''
    displayName.value = ''
    permissions.value = []
    roles.value = []
    setAccessToken(null)
    localStorage.removeItem(STORAGE_KEY)
  }

  function can(permission: string): boolean {
    return permissions.value.includes(permission)
  }

  return {
    token,
    actorId,
    displayName,
    permissions,
    roles,
    signIn,
    restore,
    signOut,
    can,
  }
})
