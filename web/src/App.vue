<template>
  <AuthView v-if="!user" @authed="onAuthed" />

  <div v-else class="app-shell" :class="{ controlling: mobileTab === 'control' }"
    @gesturestart="guardPageZoom" @gesturechange="guardPageZoom" @gestureend="guardPageZoom" @touchmove="guardPageZoom">
    <!-- macOS 风格毛玻璃统一顶栏 -->
    <header class="top-header">
      <div class="top-header-inner">
        <div class="header-left">
          <div class="brand-emblem" aria-hidden="true">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#ffffff" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round">
              <rect x="2.5" y="3.5" width="19" height="13.5" rx="2.5" />
              <path d="M8.5 20.5h7M12 17v3.5" />
            </svg>
            <span class="emblem-live-dot" :class="wsConnected ? 'online' : 'busy'"></span>
          </div>
          <span class="brand-name">Freefall Remote</span>
          <span class="ws-state" :class="wsConnected ? 'ok' : 'warn'" role="status">
            <span class="dot" :class="wsConnected ? 'online' : 'busy'"></span>
            <span>{{ wsConnected ? '实时通道' : '重连中…' }}</span>
          </span>
        </div>

        <div class="header-right">
          <MobileAccessPopover v-if="isLocalHost" :device="activeDevice" :display-id="activeDisplayId" @toast="showToast" />
          <button
            type="button"
            class="header-icon-btn"
            :title="currentTheme === 'dark' ? '切换浅色外观' : '切换深色外观'"
            :aria-label="currentTheme === 'dark' ? '切换浅色外观' : '切换深色外观'"
            @click="toggleTheme"
          >
            <svg v-if="currentTheme === 'dark'" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <circle cx="12" cy="12" r="4" />
              <path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41" />
            </svg>
            <svg v-else width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z" />
            </svg>
          </button>

          <span class="user-pill">
            <span class="user-avatar" aria-hidden="true">{{ userInitial }}</span>
            <span class="user-tag">{{ user.username }}</span>
          </span>

          <button type="button" class="logout-btn" @click="doLogout">退出</button>
        </div>
      </div>
    </header>

    <!-- 桌面端双栏工作台 / 移动端按 iOS 底部 Tab 切换 -->
    <main class="main-grid">
      <div class="col-screen" :class="{ 'mob-hide': mobileTab !== 'control' }">
        <ScreenStage
          ref="screenStage"
          :key="activeDeviceId + ':' + activeDisplayId"
          :device="activeDevice"
          :devices="devices"
          :connected="wsConnected"
          @select-device="selectDevice"
          @open-app="openApp"
          :display-id="activeDisplayId"
          :frame-src="frameSrc"
          :network-ms="networkMs"
          :stream-state="effectiveStreamState"
          :local-preview="isSelf"
          :preview-paused="previewPaused"
          @toggle-preview="togglePreview"
          :frame-meta="frameMeta"
          :is-running="isDeviceRunning"
          :live-trace="liveTrace"
          :live-step="liveStep"
          :active-model-name="activeModelName"
          :active-model-status="activeModelStatus"
          :active-profile-id="activeProfileId"
          :pending-confirm="pendingConfirm"
          :recent-tasks="recentTasks"
          @change-display="onChangeDisplay"
          @mouse="sendMouse"
          @key="sendKey"
          @direct-text="sendDirectText"
          @start-task="startTask"
          @abort-task="abortTask"
          @confirm-reply="replyConfirm"
          @open-devices="mobileTab = 'devices'"
          @open-models="mobileTab = 'models'"
          @request-pair="onRequestPair"
          @toast="showToast"
        />
      </div>

      <aside class="col-side">
        <div :class="{ 'mob-hide': mobileTab !== 'devices' }">
          <DevicePanel
            ref="devicePanelRef"
            :username="user.username"
            :devices="devices"
            :active-device-id="activeDeviceId"
            @select="selectDevice"
            @refresh="refreshAll"
            @toast="showToast"
          />
        </div>

        <div :class="{ 'mob-hide': mobileTab !== 'models' }">
          <ModelPanel
            :presets="presets"
            :profiles="profiles"
            :active-device-id="activeDeviceId"
            :active-device-profile-id="activeProfileId"
            @refresh="refreshAll"
            @toast="showToast"
          />
        </div>
      </aside>
    </main>

    <!-- iOS 风格毛玻璃底部 Tab Bar -->
    <nav class="mobile-nav" :class="{ running: isDeviceRunning }" aria-label="主导航">
      <button type="button" :class="{ on: mobileTab === 'devices' }" @click="mobileTab = 'devices'">
        <span class="nav-icon-wrap">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <rect x="2.5" y="3.5" width="19" height="13.5" rx="2.5" />
            <path d="M8.5 20.5h7M12 17v3.5" />
          </svg>
          <span v-if="!devices.length || devices.some(d => d.approval)" class="nav-badge"></span>
        </span>
        <span>设备</span>
      </button>

      <button type="button" :class="{ on: mobileTab === 'control' }" @click="mobileTab = 'control'">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <rect x="3" y="4" width="18" height="16" rx="3" />
          <path d="M9 10l3 3-3 3M13.5 16H17" />
        </svg>
        <span>控屏</span>
      </button>

      <button type="button" :class="{ on: mobileTab === 'models' }" @click="mobileTab = 'models'">
        <span class="nav-icon-wrap">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M12 2.5L3 7l9 4.5L21 7l-9-4.5z" />
            <path d="M3 17l9 4.5 9-4.5" />
            <path d="M3 12l9 4.5 9-4.5" />
          </svg>
          <span v-if="activeModelStatus !== 'passed'" class="nav-badge"></span>
        </span>
        <span>模型</span>
      </button>
      <button v-if="isDeviceRunning" type="button" class="nav-stop" :disabled="!wsConnected"
        :aria-label="'急停 ' + activeDevice?.name" @click="abortTask">
        <strong>急停</strong>
        <span>{{ activeDevice?.name }}</span>
      </button>
    </nav>

    <div v-if="toastText" class="toast-global" role="status" aria-live="polite">{{ toastText }}</div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  api,
  buildClientWsUrl,
  getSavedToken,
  setSavedToken,
  type Approval,
  type DeviceDTO,
  type ModelPresetTemplate,
  type ModelProfileDTO,
  type StreamStateDTO,
  type TaskRunDTO,
  type UserProfile,
} from './api/client'
import AuthView from './components/AuthView.vue'
import DevicePanel from './components/DevicePanel.vue'
import MobileAccessPopover from './components/MobileAccessPopover.vue'
import ModelPanel from './components/ModelPanel.vue'
import { ScreenVideo, videoPacket } from './utils/screenVideo'
import ScreenStage from './components/ScreenStage.vue'
import { currentTheme, toggleTheme } from './utils/theme'

const user = ref<UserProfile | null>(null)
const devices = ref<DeviceDTO[]>([])
const presets = ref<ModelPresetTemplate[]>([])
const profiles = ref<ModelProfileDTO[]>([])
const recentTasks = ref<TaskRunDTO[]>([])
const activeDeviceId = ref('')
const activeDisplayId = ref(1)
const activeQuality = ref('standard')
const mobileTab = ref<'control' | 'devices' | 'models'>('control')
const devicePanelRef = ref<InstanceType<typeof DevicePanel> | null>(null)

const wsConnected = ref(false)
const frameSrc = ref('')
const frameMeta = ref<{ srcWidth: number; srcHeight: number } | null>(null)
const streamState = ref<StreamStateDTO | null>(null)
const liveTrace = ref('')
const liveStep = ref(0)
const pendingConfirm = ref<Approval | null>(null)
const toastText = ref('')

// 合并服务端状态通知与客户端实际渲染通道，避免硬件编码失败回退 WebP 时虚报 H.264
const effectiveStreamState = computed<StreamStateDTO | null>(() => {
  const actualCodec: 'h264' | 'webp' | null =
    frameSrc.value === 'h264' ? 'h264' : frameSrc.value ? 'webp' : null
  if (!streamState.value) {
    if (!actualCodec) return null
    const q = (['eco', 'standard', 'hd'].includes(activeQuality.value) ? activeQuality.value : 'standard') as StreamStateDTO['requestedQuality']
    return { codec: actualCodec, requestedQuality: q, effectiveQuality: q, adapted: false, remote: location.protocol === 'https:' }
  }
  if (!actualCodec) return streamState.value
  return {
    ...streamState.value,
    codec: actualCodec,
    adapted: actualCodec === 'h264' ? streamState.value.adapted : false,
  }
})

let tasksVersion = 0
let lastFrameAt = 0
const screenStage = ref<InstanceType<typeof ScreenStage> | null>(null)
const video = new ScreenVideo(async frame => {
  frameSrc.value = 'h264'
  lastFrameAt = Date.now()
  await nextTick()
  if (frameSrc.value === 'h264') screenStage.value?.drawVideo(frame)
}, () => {
  if (wsConnected.value && needsScreen()) subscribeActiveScreen()
})
watch(frameSrc, src => { if (!src) video.close() }, { flush: 'sync' })
const networkMs = ref<number | null>(null)
let lastPong = 0
let watchTimer = 0
const phone = window.matchMedia('(max-width: 860px), (pointer: coarse) and (max-height: 500px) and (max-width: 1024px)')
// Safari and embedded iOS browsers may dispatch native gestures independently of touch-action.
function guardPageZoom(event: Event) {
  if (!phone.matches || mobileTab.value !== 'control' || !event.cancelable) return
  if ('touches' in event && (event as TouchEvent).touches.length < 2) return
  event.preventDefault()
}
// 仅原生面板提供自身设备 ID。手机和其它电脑仍自动接收画面。
const localId = (window as Window & { atrolLocalDeviceId?: string }).atrolLocalDeviceId
const isSelf = computed(() => !!localId && activeDeviceId.value === localId)
const previewEnabled = ref(false)
const previewPaused = computed(() => isSelf.value && !previewEnabled.value)
function togglePreview() {
  previewEnabled.value = !previewEnabled.value
  syncVisibility()
}
function needsScreen() {
  return !previewPaused.value && !document.hidden && (!phone.matches || mobileTab.value === 'control')
}
function syncVisibility() {
  if (!user.value || !wsConnected.value) return
  if (!needsScreen()) {
    if (activeDevice.value && activeDevice.value.status !== 'offline') {
      sendWs({ type: 'screen.unsubscribe', device_id: activeDeviceId.value })
    }
    frameSrc.value = ''
    frameMeta.value = null
    streamState.value = null
    return
  }
  if (Date.now() - lastPong > 22000) connectWs()
  else if (!frameSrc.value) subscribeActiveScreen()
}
watch(mobileTab, () => {
  if (!phone.matches) return
  syncVisibility()
  window.scrollTo(0, 0)
})
let ws: WebSocket | null = null
let reconnectTimer: number | null = null
let toastTimer: number | null = null

const userInitial = computed(() => (user.value?.username?.trim().charAt(0) || 'U').toUpperCase())

const isLocalHost = computed(() => {
  const h = window.location.hostname
  return h === 'localhost' || h === '127.0.0.1' || h.startsWith('192.168.') || h.startsWith('10.') || h.startsWith('172.')
})

const activeDevice = computed(() => devices.value.find((d) => d.id === activeDeviceId.value) || null)

const isDeviceRunning = computed(() => !!activeDevice.value?.active_task_id || activeDevice.value?.status === 'busy')

const activeProfileId = computed(() => {
  if (activeDevice.value?.active_model_profile_id) return activeDevice.value.active_model_profile_id
  return profiles.value.find((p) => p.is_default)?.id || profiles.value[0]?.id || null
})

const activeProfile = computed(() => profiles.value.find((p) => p.id === activeProfileId.value) || null)

const activeModelName = computed(() => (activeProfile.value ? activeProfile.value.model_name : ''))

const activeModelStatus = computed<'none' | 'untested' | 'passed' | 'failed'>(() => {
  if (!activeProfile.value) return 'none'
  return activeProfile.value.last_test_status
})

function showToast(msg: string) {
  toastText.value = msg
  if (toastTimer) window.clearTimeout(toastTimer)
  toastTimer = window.setTimeout(() => {
    toastText.value = ''
  }, 2800)
}

onMounted(async () => {
  watchTimer = window.setInterval(checkConnection, 5000)
  document.addEventListener('visibilitychange', syncVisibility)
  phone.addEventListener('change', syncVisibility)
  if (!getSavedToken()) return
  try {
    user.value = await api.me()
    await bootstrapWorkspace()
  } catch {
    if (user.value) {
      connectWs()
      showToast('部分信息未加载，请稍后刷新')
    } else {
      setSavedToken('')
    }
  }
})

onBeforeUnmount(() => {
  video.close()
  window.clearInterval(watchTimer)
  document.removeEventListener('visibilitychange', syncVisibility)
  phone.removeEventListener('change', syncVisibility)
  closeWs()
})

async function onAuthed(u: UserProfile) {
  user.value = u
  await bootstrapWorkspace()
}

async function bootstrapWorkspace() {
  await refreshAll()
  connectWs()
}

async function refreshAll() {
  const [devList, presetList, profileList] = await Promise.all([
    api.listDevices(),
    api.listPresets(),
    api.listProfiles(),
  ])
  const oldId = activeDeviceId.value
  devices.value = devList
  presets.value = presetList
  profiles.value = profileList
  ensureActiveDevice()
  if (oldId !== activeDeviceId.value) {
    clearTarget()
    if (wsConnected.value) subscribeActiveScreen()
  }
  await refreshTasks()
}

async function refreshTasks() {
  const id = activeDeviceId.value
  const version = ++tasksVersion
  if (!id) return
  try {
    const rows = await api.listTasks(id)
    if (version === tasksVersion && id === activeDeviceId.value) recentTasks.value = rows
  } catch {
    // 忽略任务历史拉取失败
  }
}

function ensureActiveDevice() {
  if (activeDeviceId.value && devices.value.some((d) => d.id === activeDeviceId.value)) return
  const saved = localStorage.getItem('ffr.last.' + user.value?.id)
  const preferred = devices.value.find(d => d.id === saved) || devices.value.find((d) => d.status !== 'offline') || devices.value[0]
  if (preferred) {
    activeDeviceId.value = preferred.id
    activeDisplayId.value = preferred.displays[0]?.display_id || 1
  } else {
    activeDeviceId.value = ''
  }
}

function clearTarget() {
  ++tasksVersion
  recentTasks.value = []
  frameSrc.value = ''
  frameMeta.value = null
  streamState.value = null
  pendingConfirm.value = activeDevice.value?.approval || null
  liveTrace.value = activeDevice.value?.active_task_summary || ''
  liveStep.value = 0
  activeQuality.value = 'standard'
}

function checkConnection() {
  if (document.hidden || !user.value || !wsConnected.value) return
  const now = Date.now()
  for (const d of devices.value) {
    if (d.approval && d.approval.expires * 1000 <= now) d.approval = null
  }
  if (pendingConfirm.value && pendingConfirm.value.expires * 1000 <= now) pendingConfirm.value = null
  if (now - lastPong > 22000) {
    connectWs()
    return
  }
  sendWs({ type: 'client.ping', sent: performance.now() })
  if (needsScreen() && now - lastFrameAt > 9000 && activeDevice.value?.status !== 'offline') {
    frameSrc.value = ''
    frameMeta.value = null
    subscribeActiveScreen()
  }
}

function connectWs() {
  closeWs()
  const socket = new WebSocket(buildClientWsUrl())
  let receipts = false
  const acknowledge = () => {
    if (receipts && socket.readyState === WebSocket.OPEN) socket.send('{"type":"screen.ack"}')
  }
  socket.binaryType = 'arraybuffer'
  ws = socket
  socket.onopen = () => {
    if (socket !== ws || !user.value) return
    lastPong = Date.now()
    wsConnected.value = true
    networkMs.value = null
    sendWs({ type: 'client.ping', sent: performance.now() })
    void refreshTasks()
    subscribeActiveScreen()
  }
  socket.onmessage = (ev) => {
    if (socket !== ws) return
    try {
      if (ev.data instanceof ArrayBuffer) {
        acknowledge()
        const packet = videoPacket(ev.data)
        if (!packet || !video.enabled || !needsScreen() || packet.device !== activeDeviceId.value ||
            packet.display !== activeDisplayId.value || activeDevice.value?.status === 'offline') return
        if (packet.key) frameMeta.value = { srcWidth: packet.srcWidth, srcHeight: packet.srcHeight }
        video.push(packet.key, packet.data)
        return
      }
      const message = JSON.parse(ev.data)
      if (message.type === 'devices.update' && message.frame_ack) receipts = true
      if (message.type === 'screen.frame') acknowledge()
      handleWsMessage(message)
    } catch {
      // 忽略异常帧
    }
  }
  socket.onclose = async () => {
    if (socket !== ws) return
    pendingConfirm.value = null
    wsConnected.value = false
    frameSrc.value = ''
    frameMeta.value = null
    if (user.value) {
      if (isDeviceRunning.value) showToast('连接中断，任务状态待确认')
      // Browser sockets authenticate with the HttpOnly cookie. Stop the reconnect loop
      // if that session expired or another tab signed into a different account.
      try {
        const response = await fetch('/api/auth/me', { credentials: 'same-origin', cache: 'no-store', signal: AbortSignal.timeout(4000) })
        const current = response.ok ? await response.json() : null
        if (socket !== ws) return
        if (response.status === 401 || (current && current.id !== user.value?.id)) {
          clearWorkspace()
          return
        }
      } catch { /* 网络仍然离线，下次重连时再检查 */ }
      if (socket !== ws || !user.value) return
      reconnectTimer = window.setTimeout(connectWs, 2500)
    }
  }
}

function closeWs() {
  frameSrc.value = ''
  frameMeta.value = null
  streamState.value = null
  pendingConfirm.value = null
  if (reconnectTimer) {
    window.clearTimeout(reconnectTimer)
    reconnectTimer = null
  }
  if (ws) {
    ws.onmessage = null
    ws.onopen = null
    ws.onclose = null
    ws.close()
    ws = null
  }
  wsConnected.value = false
}

function sendWs(payload: Record<string, unknown>) {
  if (ws && ws.readyState === WebSocket.OPEN && wsConnected.value) {
    if (['apps.open', 'apps.close', 'task.start', 'input.text'].includes(String(payload.type))) {
      payload.request_id = Array.from(crypto.getRandomValues(new Uint32Array(4))).join('-')
    }
    ws.send(JSON.stringify(payload))
    return true
  }
  showToast('连接已断开，操作未发送')
  return false
}

function subscribeActiveScreen() {
  video.close()
  const dev = activeDevice.value
  if (!wsConnected.value || !needsScreen() || !dev || dev.status === 'offline') {
    frameSrc.value = ''
    frameMeta.value = null
    streamState.value = null
    return
  }
  lastFrameAt = Date.now()
  sendWs({
    type: 'screen.subscribe',
    frame_ack: true,
    stream_state: true,
    codec: video.enabled ? 'h264' : 'webp',
    device_id: dev.id,
    display_id: activeDisplayId.value,
    quality: activeQuality.value,
  })
}

function handleWsMessage(msg: Record<string, unknown>) {
  const t = String(msg.type || '')
  if (t === 'server.pong') {
    lastPong = Date.now()
    if (typeof msg.sent === 'number') networkMs.value = Math.max(1, Math.round(performance.now() - msg.sent))
  }
  if (t === 'devices.update' && Array.isArray(msg.devices)) {
    const prevOnline = activeDevice.value?.status !== 'offline' && Boolean(activeDevice.value)
    const prevId = activeDeviceId.value
    if ((msg.devices as DeviceDTO[]).some(d => d.user_id !== user.value?.id)) {
      clearWorkspace()
      return
    }
    devices.value = msg.devices as DeviceDTO[]
    ensureActiveDevice()
    if (prevId !== activeDeviceId.value) {
      clearTarget()
      void refreshTasks()
    }
    pendingConfirm.value = activeDevice.value?.approval || null
    const displays = activeDevice.value?.displays
    if (displays?.length && !displays.some(d => d.display_id === activeDisplayId.value)) {
      activeDisplayId.value = displays[0].display_id
      frameSrc.value = ''
      frameMeta.value = null
      subscribeActiveScreen()
      return
    }
    const nowOnline = activeDevice.value?.status !== 'offline' && Boolean(activeDevice.value)
    if (!prevOnline && nowOnline) void refreshTasks()
    if ((!prevOnline && nowOnline) || (prevId !== activeDeviceId.value && nowOnline)) {
      subscribeActiveScreen()
    } else if (!nowOnline) {
      frameSrc.value = ''
      frameMeta.value = null
    }
  } else if (t === 'stream.state') {
    if (msg.device_id !== activeDeviceId.value || Number(msg.display_id) !== activeDisplayId.value) return
    const normalizeQ = (val: unknown): StreamStateDTO['requestedQuality'] =>
      val === 'eco' || val === 'hd' ? val : 'standard'
    const qualityNames: Record<StreamStateDTO['requestedQuality'], string> = {
      eco: '省流',
      standard: '标准',
      hd: '高清',
    }
    const prev = streamState.value
    const next: StreamStateDTO = {
      codec: msg.codec === 'h264' ? 'h264' : 'webp',
      requestedQuality: normalizeQ(msg.requested_quality),
      effectiveQuality: normalizeQ(msg.effective_quality),
      adapted: msg.adapted === true,
      remote: msg.remote === true,
    }
    streamState.value = next
    // 仅在同一请求档位发生公网自动降档或恢复时给出极克制的单句提示
    if (prev && prev.requestedQuality === next.requestedQuality) {
      if (!prev.adapted && next.adapted) {
        showToast(`公网波动，已暂切至${qualityNames[next.effectiveQuality]}保流畅`)
      } else if (prev.adapted && !next.adapted && next.effectiveQuality === next.requestedQuality) {
        showToast(`网络稳定，画质已恢复至${qualityNames[next.effectiveQuality]}`)
      }
    }
  } else if (t === 'screen.frame') {
    if (!needsScreen() || msg.device_id !== activeDeviceId.value || activeDevice.value?.status === 'offline') return
    if (Number(msg.display_id) !== activeDisplayId.value) return
    lastFrameAt = Date.now()
    video.close()
    const mime = String(msg.mime || 'image/webp')
    frameSrc.value = `data:${mime};base64,${String(msg.data || '')}`
    frameMeta.value = {
      srcWidth: Number(msg.src_width || msg.width || 0),
      srcHeight: Number(msg.src_height || msg.height || 0),
    }
  } else if (t === 'task.started' && msg.device_id === activeDeviceId.value) {
    liveTrace.value = '任务已转发，等待电脑执行'
    void refreshTasks()
  } else if (t === 'task.event' && msg.device_id === activeDeviceId.value) {
    liveTrace.value = String(msg.message || '')
    if (typeof msg.step === 'number') liveStep.value = msg.step
  } else if (t === 'task.confirm_request' && msg.device_id === activeDeviceId.value) {
    pendingConfirm.value = {
      request_id: String(msg.request_id),
      expires: Number(msg.expires),
      task_id: String(msg.task_id || ''),
      reason: String(msg.reason || '检测到敏感操作'),
    }
  } else if (t === 'task.confirm_resolved' && msg.device_id === activeDeviceId.value) {
    pendingConfirm.value = null
  } else if (t === 'task.done' && msg.device_id === activeDeviceId.value) {
    if (activeDevice.value?.active_task_id && msg.task_id !== activeDevice.value.active_task_id) {
      void refreshTasks()
      return
    }
    pendingConfirm.value = null
    liveTrace.value = String(msg.message || '任务已结束')
    showToast(liveTrace.value)
    void refreshTasks()
  } else if (t === 'apps.result' && msg.device_id === activeDeviceId.value) {
    showToast(String(msg.message))
  } else if (t === 'task.abort_sent' && msg.device_id === activeDeviceId.value) {
    showToast('急停已转发，等待电脑确认')
  } else if (t === 'error' && (!msg.device_id || msg.device_id === activeDeviceId.value)) {
    const message = String(msg.message || '操作失败')
    if (liveTrace.value === '正在等待电脑接收任务…') liveTrace.value = message
    showToast(message)
  }
}

function selectDevice(deviceId: string) {
  if (activeDevice.value && activeDevice.value.status !== 'offline' && wsConnected.value && needsScreen()) sendWs({ type: 'screen.unsubscribe', device_id: activeDeviceId.value })
  localStorage.setItem('ffr.last.' + user.value?.id, deviceId)
  activeDeviceId.value = deviceId
  const dev = devices.value.find((d) => d.id === deviceId)
  activeDisplayId.value = dev?.displays[0]?.display_id || 1
  clearTarget()
  if (mobileTab.value === 'control' || !phone.matches) subscribeActiveScreen()
  void refreshTasks()
  mobileTab.value = 'control'
}

async function onRequestPair() {
  mobileTab.value = 'devices'
  await nextTick()
  await devicePanelRef.value?.generatePairing()
}

function onChangeDisplay(displayId: number, quality: string) {
  if (displayId !== activeDisplayId.value) {
    frameSrc.value = ''
    frameMeta.value = null
  }
  activeDisplayId.value = displayId
  activeQuality.value = quality
  subscribeActiveScreen()
}

function openApp(id: string, windowToken?: string) {
  if (!frameSrc.value || activeDevice.value?.status !== 'online') return
  if (sendWs({ type: windowToken ? 'apps.close' : 'apps.open', device_id: activeDeviceId.value, app_id: id, window: windowToken })) showToast('等待 ' + activeDevice.value.name + ' 响应…')
}

function sendMouse(payload: { action: string; x: number; y: number; display_id: number; dx?: number; dy?: number }) {
  if (!activeDeviceId.value || !frameSrc.value) return
  sendWs({ type: 'input.mouse', device_id: activeDeviceId.value, ...payload })
}

function sendKey(key: string) {
  if (!activeDeviceId.value || !frameSrc.value) return
  sendWs({ type: 'input.keyboard', device_id: activeDeviceId.value, key })
}

function sendDirectText(text: string, pressEnter: boolean, onSent: () => void) {
  if (!activeDeviceId.value || !frameSrc.value) return
  if (sendWs({ type: 'input.text', device_id: activeDeviceId.value, text, press_enter: pressEnter })) onSent()
}

function startTask(payload: {
  prompt: string
  mode: 'dry-run' | 'live'
  display_id: number
  input_type: 'text' | 'voice'
  confirmations: boolean
}) {
  if (!activeDeviceId.value) return
  liveStep.value = 0
  liveTrace.value = '正在等待电脑接收任务…'
  sendWs({
    type: 'task.start',
    device_id: activeDeviceId.value,
    model_profile_id: activeProfileId.value,
    ...payload,
  })
}

function abortTask() {
  if (!activeDeviceId.value) return
  pendingConfirm.value = null
  sendWs({ type: 'task.abort', device_id: activeDeviceId.value, task_id: activeDevice.value?.active_task_id })
}

function replyConfirm(allow: boolean) {
  if (!activeDeviceId.value) return
  const approval = pendingConfirm.value
  if (!approval || !sendWs({ type: 'task.confirm_reply', device_id: activeDeviceId.value, allow,
    task_id: approval.task_id, request_id: approval.request_id })) return
  pendingConfirm.value = null
}

async function doLogout() {
  const logout = api.logout().catch(() => {})
  clearWorkspace()
  await logout
}

function clearWorkspace() {
  closeWs()
  setSavedToken('')
  user.value = null
  devices.value = []
  profiles.value = []
  presets.value = []
  toastText.value = ''
  mobileTab.value = 'control'
  activeDeviceId.value = ''
  clearTarget()
  recentTasks.value = []
}
</script>

<style scoped>
.app-shell {
  min-height: 100dvh;
  display: flex;
  flex-direction: column;
}

.top-header {
  position: sticky;
  top: 0;
  z-index: 30;
  background: var(--surface-glass);
  backdrop-filter: saturate(180%) blur(20px);
  -webkit-backdrop-filter: saturate(180%) blur(20px);
  border-bottom: 1px solid var(--separator);
}

.top-header-inner {
  max-width: 1360px;
  margin: 0 auto;
  height: 52px;
  padding: 0 18px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.header-left,
.header-right {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.brand-emblem {
  position: relative;
  width: 26px;
  height: 26px;
  border-radius: 7px;
  background: linear-gradient(180deg, #1b86f5 0%, #0071e3 100%);
  box-shadow: 0 2px 6px rgba(0, 113, 227, 0.25);
  display: grid;
  place-items: center;
  flex-shrink: 0;
}

.emblem-live-dot {
  display: none;
  position: absolute;
  right: -2px;
  bottom: -2px;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  border: 1.5px solid var(--surface);
  background: var(--ok);
}

.emblem-live-dot.busy {
  background: var(--warn);
}

.brand-name {
  font-family: var(--font-display);
  font-size: 15.5px;
  font-weight: 600;
  letter-spacing: -0.02em;
  color: var(--fg);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.ws-state {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  font-weight: 500;
  padding: 3px 9px;
  border-radius: 999px;
  white-space: nowrap;
}

.ws-state.ok {
  background: var(--ok-dim);
  color: var(--ok-text);
}

.ws-state.warn {
  background: var(--warn-dim);
  color: var(--warn-text);
}

.header-icon-btn {
  width: 32px;
  height: 32px;
  border-radius: 999px;
  background: var(--surface-secondary);
  color: var(--muted);
  display: grid;
  place-items: center;
  transition: background-color 0.16s var(--ease-apple), color 0.16s var(--ease-apple);
}

.header-icon-btn:hover {
  background: var(--surface-tertiary);
  color: var(--fg);
}

.user-pill {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 3px 10px 3px 4px;
  border-radius: 999px;
  background: var(--surface-secondary);
}

.user-avatar {
  width: 22px;
  height: 22px;
  border-radius: 50%;
  background: var(--accent);
  color: #ffffff;
  font-size: 11px;
  font-weight: 600;
  display: grid;
  place-items: center;
}

.user-tag {
  font-size: 12.5px;
  font-weight: 500;
  color: var(--fg);
  max-width: 110px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.logout-btn {
  font-size: 12.5px;
  font-weight: 500;
  color: var(--muted);
  padding: 6px 10px;
  border-radius: 999px;
  transition: background-color 0.16s var(--ease-apple), color 0.16s var(--ease-apple);
}

.logout-btn:hover {
  color: var(--fg);
  background: var(--surface-secondary);
}

.main-grid {
  width: 100%;
  max-width: 1360px;
  margin: 0 auto;
  padding: 18px 18px 24px;
  display: grid;
  grid-template-columns: minmax(0, 1.38fr) minmax(350px, 0.86fr);
  gap: 18px;
  align-items: start;
  flex: 1;
}

.col-screen,
.col-side {
  min-width: 0;
  max-width: 100%;
}

.col-side {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.mobile-nav {
  display: none;
}

.nav-icon-wrap {
  position: relative;
  display: inline-flex;
}

.nav-badge {
  position: absolute;
  top: -2px;
  right: -4px;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--warn);
}

@media (max-width: 860px), (pointer: coarse) and (max-height: 500px) and (max-width: 1024px) {
  .controlling { touch-action: pan-x pan-y; }
  .top-header { padding-top: env(safe-area-inset-top, 0px); }
  .top-header-inner {
    height: 48px;
    padding: 0 max(12px, env(safe-area-inset-right)) 0 max(12px, env(safe-area-inset-left));
  }

  .header-right, .header-left { gap: 6px; }
  .header-right { flex-shrink: 0; }
  .logout-btn { white-space: nowrap; min-height: 40px; padding: 0 6px; }
  .emblem-live-dot { display: block; }
  /* 移动端正常在线时状态已融入品牌图标右下角绿点，仅异常重连时展开提示胶囊 */
  .ws-state.ok { display: none; }
  .ws-state.warn { padding: 3px 8px; }
  .brand-emblem { flex-shrink: 0; }
  .brand-name { font-size: 14px; }
  .user-pill {
    display: none;
  }

  .main-grid {
    padding: 10px max(10px, env(safe-area-inset-right)) calc(74px + env(safe-area-inset-bottom)) max(10px, env(safe-area-inset-left));
    grid-template-columns: minmax(0, 1fr);
    gap: 12px;
  }

  .mob-hide {
    display: none !important;
  }

  .mobile-nav {
    position: fixed;
    left: 0;
    right: 0;
    bottom: 0;
    z-index: 40;
    background: var(--surface-glass-strong);
    backdrop-filter: saturate(180%) blur(20px);
    -webkit-backdrop-filter: saturate(180%) blur(20px);
    border-top: 1px solid var(--separator);
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    padding: 6px max(8px, env(safe-area-inset-right)) max(8px, env(safe-area-inset-bottom)) max(8px, env(safe-area-inset-left));
  }

  .mobile-nav button {
    min-height: 44px;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 3px;
    font-size: 11px;
    font-weight: 500;
    color: var(--dim);
    transition: color 0.16s var(--ease-apple);
  }

  .mobile-nav.running { grid-template-columns: repeat(4,minmax(0,1fr)); }
  .mobile-nav .nav-stop { color: white; background: var(--danger); border-radius: 14px; min-width: 0; }
  .nav-stop strong { font-size: 14px; }
  .nav-stop span { display: block; max-width: 95%; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .mobile-nav button.on {
    color: var(--accent-text);
    font-weight: 600;
  }
}
@media (max-width: 375px) {
  .brand-name { font-size: 13.5px; }
}
@media (max-width: 355px) {
  .brand-name { display: none; }
}
@media (max-width: 480px) {
  .header-left:has(.warn) .brand-name { display: none; }
}
</style>
