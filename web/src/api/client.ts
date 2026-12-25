/**
 * Freefall Remote 强类型 API 与 WebSocket 客户端封装。
 * 所有请求均附带 Bearer Token，并统一处理错误文案。
 */

export interface UserProfile {
  id: number
  username: string
  created_at: number
}

export interface DisplayInfo {
  display_id: number
  x: number
  y: number
  width: number
  height: number
  is_main: boolean
  label: string
}

export interface QuickApp { id: string; name: string; running: boolean; window?: string }
export interface Approval { task_id: string; request_id: string; reason: string; expires: number }

export interface StreamStateDTO {
  codec: 'h264' | 'webp'
  requestedQuality: 'eco' | 'standard' | 'hd'
  effectiveQuality: 'eco' | 'standard' | 'hd'
  adapted: boolean
  remote: boolean
}

export interface DeviceDTO {
  id: string
  user_id: number
  name: string
  os_type: string
  status: 'online' | 'busy' | 'locked' | 'offline' | 'revoked'
  latency_ms: number | null
  last_seen_at: number | null
  active_model_profile_id: string | null
  active_task_summary: string | null
  active_task_id?: string | null
  approval?: Approval | null
  apps?: QuickApp[] | null
  displays: DisplayInfo[]
  viewer_count?: number
  controller_count?: number
  agent_version: string
  created_at: number
}

export interface PairingCreateResponse {
  code: string
  expires_at: number
  command_hint: string
}

export interface ModelPresetTemplate {
  code: string
  title: string
  subtitle: string
  vendor: string
  base_url: string
  default_model: string
  recommended_models: string[]
  default_stt: string
  requires_key: boolean
  recommended: boolean
}

export interface ModelProfileDTO {
  id: string
  user_id: number
  name: string
  template_code: string
  vendor: string
  base_url: string
  model_name: string
  stt_spec: string
  key_masked: string
  has_key: boolean
  is_default: boolean
  last_test_status: 'untested' | 'passed' | 'failed'
  last_test_message: string
  last_test_ms: number | null
  updated_at: number
}

export interface ModelTestResult {
  ok: boolean
  latency_ms: number
  reply: string
  message: string
}

export interface TaskRunDTO {
  id: string
  user_id: number
  device_id: string
  model_name: string
  input_type: 'text' | 'voice'
  prompt_text: string
  display_id: number
  mode: 'dry-run' | 'live'
  status: 'queued' | 'running' | 'waiting_confirm' | 'succeeded' | 'failed' | 'aborted'
  step_count: number
  last_message: string
  started_at: number
  finished_at: number | null
}

export interface NetworkAccessDTO {
  status: 'stopped' | 'starting' | 'online' | 'error' | 'unavailable'
  external?: boolean
  public_url: string
  lan_url: string
  available: boolean
  error_message: string
  register_closed: boolean
}

const TOKEN_STORAGE_KEY = 'ffr_token_v1'

export function getSavedToken(): string {
  return localStorage.getItem(TOKEN_STORAGE_KEY) || ''
}

export function setSavedToken(token: string): void {
  if (token) localStorage.setItem(TOKEN_STORAGE_KEY, token)
  else localStorage.removeItem(TOKEN_STORAGE_KEY)
}

async function req<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getSavedToken()
  const headers = new Headers(init.headers || {})
  if (token) headers.set('Authorization', `Bearer ${token}`)
  if (init.body && !(init.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  const resp = await fetch(path, { ...init, headers, credentials: 'same-origin' })
  if (!resp.ok) {
    let msg = `请求失败 (${resp.status})`
    try {
      const data = await resp.json()
      if (data?.detail) msg = String(data.detail)
    } catch {
      // ignore json parse error
    }
    throw new Error(msg)
  }
  return (await resp.json()) as T
}

export interface ShareInfo {
  id: string
  name: string
  permission: 'view' | 'control'
  expires_at: number
  connected: boolean
}

export const api = {
  // 仅创建响应包含访客凭证，列表仅用于查看状态和撤销。
  shares: () => req<ShareInfo[]>('/api/shares'),
  createShare: (device_id: string, display_id: number, permission: ShareInfo['permission'], minutes: number) =>
    req<ShareInfo & { url: string }>('/api/shares', {
      method: 'POST', body: JSON.stringify({ device_id, display_id, permission, minutes }),
    }),
  revokeShare: (id: string) => req('/api/shares/' + encodeURIComponent(id), { method: 'DELETE' }),
  authStatus: () => req<{ initialized: boolean; allow_register: boolean }>('/api/auth/status'),
  register: (username: string, password: string) =>
    req<{ token: string; user: UserProfile }>('/api/auth/register', {
      method: 'POST',
      body: JSON.stringify({ username, password }),
    }),
  login: (username: string, password: string) =>
    req<{ token: string; user: UserProfile }>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ username, password }),
    }),
  me: () => req<UserProfile>('/api/auth/me'),
  logout: () => req<{ ok: boolean }>('/api/auth/logout', { method: 'POST' }),

  listDevices: () => req<DeviceDTO[]>('/api/devices'),
  createPairing: () => req<PairingCreateResponse>('/api/devices/pairing', { method: 'POST' }),
  updateDevice: (deviceId: string, body: { name?: string; active_model_profile_id?: string }) =>
    req<DeviceDTO>(`/api/devices/${encodeURIComponent(deviceId)}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    }),
  revokeDevice: (deviceId: string) =>
    req<{ ok: boolean }>(`/api/devices/${encodeURIComponent(deviceId)}`, { method: 'DELETE' }),

  listPresets: () => req<ModelPresetTemplate[]>('/api/models/presets'),
  listProfiles: () => req<ModelProfileDTO[]>('/api/models/profiles'),
  createProfile: (body: {
    name: string
    template_code: string
    vendor: string
    base_url: string
    model_name: string
    stt_spec: string
    api_key?: string
    is_default?: boolean
  }) => req<ModelProfileDTO>('/api/models/profiles', { method: 'POST', body: JSON.stringify(body) }),
  updateProfile: (
    id: string,
    body: {
      name: string
      template_code: string
      vendor: string
      base_url: string
      model_name: string
      stt_spec: string
      api_key?: string
      is_default?: boolean
    }
  ) => req<ModelProfileDTO>(`/api/models/profiles/${encodeURIComponent(id)}`, { method: 'PUT', body: JSON.stringify(body) }),
  deleteProfile: (id: string) =>
    req<{ ok: boolean }>(`/api/models/profiles/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  testModel: (body: {
    profile_id?: string
    vendor?: string
    base_url?: string
    model_name?: string
    api_key?: string
  }) => req<ModelTestResult>('/api/models/test', { method: 'POST', body: JSON.stringify(body) }),
  fetchRemoteModels: (body: {
    profile_id?: string
    vendor?: string
    base_url?: string
    api_key?: string
  }) => req<{ models: string[]; source_url: string }>('/api/models/remote', { method: 'POST', body: JSON.stringify(body) }),

  listTasks: (deviceId?: string) =>
    req<TaskRunDTO[]>(deviceId ? `/api/tasks?device_id=${encodeURIComponent(deviceId)}` : '/api/tasks'),

  getNetworkAccess: () => req<NetworkAccessDTO>('/api/network/access'),
  startPublicTunnel: () => req<NetworkAccessDTO>('/api/network/public/start', { method: 'POST' }),
  stopPublicTunnel: () => req<NetworkAccessDTO>('/api/network/public/stop', { method: 'POST' }),

  transcribeVoice: (wavBlob: Blob, profileId?: string) => {
    const fd = new FormData()
    fd.append('file', wavBlob, 'voice.wav')
    if (profileId) fd.append('profile_id', profileId)
    return req<{ text: string; provider: string; latency_ms: number }>('/api/voice/transcribe', {
      method: 'POST',
      body: fd,
    })
  },
}

export function buildClientWsUrl(): string {
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${proto}//${location.host}/ws/client`
}
