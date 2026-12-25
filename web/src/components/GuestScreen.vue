<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import FullscreenButton from './FullscreenButton.vue'
import TouchPad from './TouchPad.vue'
import { useScreenViewport } from '../composables/useScreenViewport'
import { offsetPointer, type PadAction } from '../utils/touchpad'
import { currentTheme, toggleTheme } from '../utils/theme'

const token = new URLSearchParams(location.hash.slice(1)).get('share')
if (location.hash) history.replaceState(history.state, '', location.pathname + location.search)

const phase = ref<'idle' | 'connecting' | 'waiting' | 'ready' | 'ended'>('idle')
const message = ref(token ? '进入后即可实时查看对方共享的电脑屏幕。' : '缺少访问凭证，请重新打开完整的分享链接。')
const name = ref('')
const expires = ref('')
const expiresShort = ref('')
const control = ref(false)
const frame = ref('')
const draft = ref('')
const danmakuDraft = ref('')
const danmakuColor = ref<'white' | 'blue' | 'amber' | 'green' | 'rose'>('white')
const danmakuOpen = ref(false)
const danmakuHint = ref('')
const danmakuHintErr = ref(false)
const pad = ref(false)
const pointerMode = ref<PadAction>('click')
const cursor = ref({ x: 0.5, y: 0.5 })
const ripple = ref<{ x: number; y: number; action: PadAction; id: number } | null>(null)
let rippleSeq = 0
const stageWrapRef = ref<HTMLElement | null>(null)
const viewportRef = ref<HTMLElement | null>(null)
const imgRef = ref<HTMLImageElement | null>(null)
const {
  zoom,
  zoomLabel,
  zoomBadgeText,
  isFullscreen,
  rotated,
  imagePoint,
  isPinching,
  viewportStyle,
  frameBoxStyle,
  updateAspectRatio,
  exitFullscreen,
  toggleFullscreen,
  cycleZoom,
  resetZoom,
  shouldIgnoreClick,
} = useScreenViewport({
  containerRef: stageWrapRef,
  viewportRef,
  imgRef,
  maxZoom: 3,
  zoomSteps: [1, 2, 3],
})
const canInput = computed(() => phase.value === 'ready' && control.value && !!frame.value)
const canDanmaku = computed(() => phase.value === 'ready' && !!frame.value)
const showDanmakuBar = computed(() => canDanmaku.value && (!control.value || danmakuOpen.value))
const fsDanmakuOpen = ref(false)
const fsHudCollapsed = ref(false)
watch(isFullscreen, (active) => {
  if (!active) {
    fsHudCollapsed.value = false
    fsDanmakuOpen.value = false
  }
})
const danmakuColors = [
  { id: 'white' as const, label: '纯白', hex: '#f5f5f7' },
  { id: 'blue' as const, label: '天蓝', hex: '#64b5ff' },
  { id: 'amber' as const, label: '琥珀', hex: '#ffd166' },
  { id: 'green' as const, label: '翡翠', hex: '#5ce68a' },
  { id: 'rose' as const, label: '珊瑚', hex: '#ff859d' },
]
const keys = [
  ['esc', 'Esc'],
  ['enter', '回车'],
  ['backspace', '退格'],
  ['tab', 'Tab'],
  ['alt+tab', '切窗'],
] as const

const pointerLabel = computed(() => {
  if (!control.value) return '仅观看模式'
  if (zoom.value > 1 && pointerMode.value === 'click') return '拖动画面 · 轻点左键'
  if (pointerMode.value === 'double') return '下一次双击'
  if (pointerMode.value === 'right_click') return '下一次右键'
  return '左键直控'
})

const statusTag = computed(() => {
  if (phase.value === 'connecting') return { text: '正在建立加密通道', cls: 'warn' }
  if (phase.value === 'waiting') return { text: '等待分享者确认', cls: 'warn' }
  if (phase.value === 'ended') return { text: '共享已结束', cls: 'muted' }
  if (!token) return { text: '链接无效', cls: 'danger' }
  return { text: '安全限时共享', cls: 'accent' }
})

let socket: WebSocket | undefined
let width = 0
let height = 0
let pending = 0
let timeout: number | undefined
let rippleTimer: number | undefined
let hintTimer: number | undefined
let lastWheelAt = 0

function guardPageZoom(event: Event) {
  if (!event.cancelable) return
  if ('touches' in event && (event as TouchEvent).touches.length < 2) return
  event.preventDefault()
}

function setDanmakuHint(text: string, isErr = false) {
  danmakuHint.value = text
  danmakuHintErr.value = isErr
  window.clearTimeout(hintTimer)
  hintTimer = window.setTimeout(() => {
    danmakuHint.value = ''
    danmakuHintErr.value = false
  }, 2400)
}

function finish(reason = '已退出共享。') {
  const old = socket
  socket = undefined
  old?.close()
  window.clearTimeout(timeout)
  window.clearTimeout(rippleTimer)
  window.clearTimeout(hintTimer)
  cancelAnimationFrame(pending)
  pending = 0
  frame.value = draft.value = danmakuDraft.value = danmakuHint.value = name.value = expires.value = expiresShort.value = ''
  control.value = pad.value = danmakuOpen.value = fsDanmakuOpen.value = fsHudCollapsed.value = danmakuHintErr.value = false
  if (isFullscreen.value) void exitFullscreen()
  resetZoom()
  pointerMode.value = 'click'
  cursor.value = { x: 0.5, y: 0.5 }
  ripple.value = null
  phase.value = 'ended'
  message.value = reason
}

function leave() {
  finish()
}
window.addEventListener('pagehide', leave)
onBeforeUnmount(() => {
  window.removeEventListener('pagehide', leave)
  finish()
})

function connect() {
  if (!token || socket) return
  phase.value = 'connecting'
  message.value = '正在验证分享链接并建立安全连接…'
  let ws: WebSocket
  try {
    ws = new WebSocket('wss://' + location.host + '/ws/share')
  } catch {
    finish('无法建立安全连接，请检查分享地址。')
    return
  }
  socket = ws
  let receipts = false
  timeout = window.setTimeout(() => finish('连接超时，请检查网络后重试。'), 20000)
  ws.onopen = () => {
    if (socket === ws) ws.send(JSON.stringify({ token, frame_ack: true }))
  }
  ws.onclose = (event) => {
    if (socket !== ws) return
    const denied = [1008, 4001, 4003, 4401, 4403].includes(event.code)
    finish(
      denied
        ? '无权访问或链接已失效，请联系分享者。'
        : phase.value === 'ready'
          ? '共享连接已断开。'
          : '无法进入共享，请检查网络或向分享者确认链接仍有效。'
    )
  }
  ws.onmessage = (event) => {
    if (socket !== ws) return
    let msg
    try {
      msg = JSON.parse(event.data)
    } catch {
      return
    }
    if (msg?.type === 'share.end') {
      finish(msg.message || '共享已结束，请联系分享者。')
    } else if (msg?.type === 'share.waiting' && phase.value === 'connecting') {
      window.clearTimeout(timeout)
      phase.value = 'waiting'
      message.value = '等待分享者允许访问…'
    } else if (msg?.type === 'share.ready') {
      if (msg.permission !== 'control' && msg.permission !== 'view') {
        finish('未获得访问权限，请联系分享者。')
        return
      }
      window.clearTimeout(timeout)
      receipts = msg.frame_ack === true
      phase.value = 'ready'
      name.value = msg.name || '共享屏幕'
      control.value = msg.permission === 'control'
      const d = new Date(msg.expires_at * 1000)
      expires.value = d.toLocaleString('zh-CN')
      expiresShort.value = d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })
    } else if (msg?.type === 'danmaku.notice') {
      if (msg.ok) setDanmakuHint('弹幕已发送到对方屏幕右下角')
      else setDanmakuHint(String(msg.message || '发送太快，请稍后再试'), true)
    } else if (msg?.type === 'screen.frame' && phase.value === 'ready' && msg.data) {
      if (receipts && ws.readyState === WebSocket.OPEN) ws.send('{"type":"screen.ack"}')
      width = Number(msg.src_width || msg.width)
      height = Number(msg.src_height || msg.height)
      if (width > 0 && height > 0) updateAspectRatio(width, height)
      frame.value = 'data:' + (msg.mime || 'image/webp') + ';base64,' + msg.data
    }
  }
}

function send(payload: Record<string, unknown>) {
  if (!canInput.value || socket?.readyState !== WebSocket.OPEN) return false
  socket.send(JSON.stringify(payload))
  return true
}

function mouse(action: PadAction | 'move' | 'scroll', dy = 0) {
  cancelAnimationFrame(pending)
  pending = 0
  send({ type: 'input.mouse', action, ...cursor.value, dy })
}

function togglePointerMode(mode: PadAction) {
  pointerMode.value = pointerMode.value === mode ? 'click' : mode
}

function point(event: MouseEvent, action: PadAction) {
  if (!canInput.value || shouldIgnoreClick(event)) return
  const box = (event.currentTarget as HTMLElement).getBoundingClientRect()
  const { x, y } = imagePoint(box, event.clientX, event.clientY)
  if (x >= 0 && x < 1 && y >= 0 && y < 1) {
    cursor.value = { x, y }
    ripple.value = { x: x * 100, y: y * 100, action, id: ++rippleSeq }
    window.clearTimeout(rippleTimer)
    rippleTimer = window.setTimeout(() => {
      ripple.value = null
    }, action === 'double' ? 460 : 380)
    mouse(action)
    if (pointerMode.value !== 'click') {
      pointerMode.value = 'click'
    }
  }
}

function onWheel(ev: WheelEvent) {
  if (!canInput.value || zoom.value > 1) return
  ev.preventDefault()
  const now = Date.now()
  if (now - lastWheelAt < 75) return
  lastWheelAt = now
  const box = (ev.currentTarget as HTMLElement).getBoundingClientRect()
  if (box.width <= 0 || box.height <= 0) return
  const pos = imagePoint(box, ev.clientX, ev.clientY)
  cursor.value = {
    x: Math.max(0, Math.min(0.999, pos.x)),
    y: Math.max(0, Math.min(0.999, pos.y)),
  }
  if (ev.deltaY) mouse('scroll', ev.deltaY > 0 ? -3 : 3)
}

function move(dx: number, dy: number) {
  if (!(width > 0 && height > 0)) return
  cursor.value = offsetPointer(cursor.value, dx, dy, width, height)
  if (!pending) pending = requestAnimationFrame(() => mouse('move'))
}

function typeText(press_enter: boolean) {
  if (draft.value && send({ type: 'input.text', text: draft.value, press_enter })) draft.value = ''
}

function sendDanmaku() {
  const text = danmakuDraft.value.trim()
  if (!text || !canDanmaku.value || socket?.readyState !== WebSocket.OPEN) return
  socket.send(JSON.stringify({ type: 'share.danmaku', text, color: danmakuColor.value }))
  danmakuDraft.value = ''
}
</script>

<template>
  <!-- 未进入 / 连接中 / 已结束：Apple 居中邀请卡 -->
  <main v-if="phase !== 'ready'" class="invite-wrap">
    <button
      type="button"
      class="theme-float"
      :aria-label="currentTheme === 'dark' ? '切换为浅色外观' : '切换为深色外观'"
      @click="toggleTheme"
    >
      <svg v-if="currentTheme === 'dark'" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
        <circle cx="12" cy="12" r="4" />
        <path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41" />
      </svg>
      <svg v-else width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
        <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z" />
      </svg>
      <span>{{ currentTheme === 'dark' ? '浅色' : '深色' }}</span>
    </button>

    <section class="invite panel-surface">
      <div class="invite-emblem" :class="{ muted: phase === 'ended' || !token, pulsing: phase === 'connecting' || phase === 'waiting' }" aria-hidden="true">
        <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
          <rect x="2.5" y="3.5" width="19" height="13.5" rx="2.5" />
          <path d="M8.5 20.5h7M12 17v3.5" />
        </svg>
      </div>

      <span class="status-pill" :class="statusTag.cls">
        <span class="dot" :class="statusTag.cls === 'warn' ? 'busy' : statusTag.cls === 'danger' ? 'danger' : statusTag.cls === 'accent' ? 'online' : 'offline'"></span>
        <span>{{ statusTag.text }}</span>
      </span>

      <h1>屏幕共享</h1>
      <p class="invite-desc" role="status">{{ message }}</p>

      <div class="invite-actions">
        <button v-if="phase === 'connecting' || phase === 'waiting'" type="button" class="btn-outline invite-btn" @click="leave">
          取消
        </button>
        <button v-else-if="token" type="button" class="btn-primary invite-btn" @click="connect">
          {{ phase === 'idle' ? '进入共享' : '重新连接' }}
        </button>
      </div>

      <div class="invite-foot">
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <rect x="3" y="11" width="18" height="11" rx="2" />
          <path d="M7 11V7a5 5 0 0 1 10 0v4" />
        </svg>
        <span>临时加密通道 · 关闭页面即断开</span>
      </div>
    </section>
  </main>

  <!-- 共享会话主视图：与主控台同源的 Apple HIG 毛玻璃顶栏 + 深黑画布 + 触控坞 -->
  <div
    v-else
    class="session-shell"
    @gesturestart="guardPageZoom"
    @gesturechange="guardPageZoom"
    @gestureend="guardPageZoom"
    @touchmove="guardPageZoom"
  >
    <header class="guest-header">
      <div class="guest-header-inner">
        <div class="gh-left">
          <div class="brand-emblem" aria-hidden="true">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#ffffff" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round">
              <rect x="2.5" y="3.5" width="19" height="13.5" rx="2.5" />
              <path d="M8.5 20.5h7M12 17v3.5" />
            </svg>
          </div>
          <h1 class="gh-title">{{ name }}</h1>
          <span class="perm-pill" :class="control ? 'is-control' : 'is-view'">
            <span class="dot online"></span>
            <span>{{ control ? '键鼠控制' : '仅可观看' }}</span>
          </span>
        </div>

        <div class="gh-right">
          <span class="exp-pill mono" :title="expires + ' 到期'">{{ expiresShort }} 到期</span>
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
          <button type="button" class="leave-btn" @click="leave">退出</button>
        </div>
      </div>
    </header>

    <main class="guest-main">
      <section class="guest-stage panel-surface">
        <!-- 深黑屏幕画布（支持全屏与双指缩放拖放） -->
        <div ref="stageWrapRef" class="stage-wrap" :class="{ 'is-fullscreen': isFullscreen }">
          <div class="screen-plane" :class="{ rotated }">
            <!-- 全屏悬浮控制条（可收起至边角，避免遮挡远程窗口右上角按钮） -->
            <div v-if="isFullscreen" class="fs-hud" :class="{ collapsed: fsHudCollapsed }" role="toolbar" aria-label="全屏控制条">
              <template v-if="fsHudCollapsed">
                <button
                  type="button"
                  class="fs-hud-btn fs-expand-pill"
                  aria-label="展开全屏控制条"
                  title="展开控制条"
                  @click="fsHudCollapsed = false"
                >
                  <span class="dot online"></span>
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                    <path d="M15 18l-6-6 6-6" />
                  </svg>
                </button>
              </template>
              <template v-else>
                <button
                  type="button"
                  class="fs-hud-btn fs-collapse-btn"
                  aria-label="收起全屏控制条"
                  title="收起至角落"
                  @click="fsHudCollapsed = true"
                >
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                    <path d="M9 18l6-6-6-6" />
                  </svg>
                </button>
                <span class="fs-title-tag">
                  <span class="dot online"></span>
                  <span>{{ name }}</span>
                </span>
                <button
                  v-if="frame"
                  type="button"
                  class="fs-hud-btn"
                  :class="{ on: zoom > 1 }"
                  aria-label="全屏切换放大倍数"
                  @click="cycleZoom"
                >
                  {{ zoomBadgeText }}
                </button>
                <button
                  v-if="frame && zoom > 1"
                  type="button"
                  class="fs-hud-btn"
                  @click="resetZoom"
                >
                  还原
                </button>
                <button
                  v-if="canInput"
                  type="button"
                  class="fs-hud-btn"
                  :class="{ on: pad }"
                  @click="pad = !pad; if (pad) fsDanmakuOpen = false"
                >
                  触控板
                </button>
                <button
                  v-if="canDanmaku"
                  type="button"
                  class="fs-hud-btn"
                  :class="{ on: fsDanmakuOpen }"
                  @click="fsDanmakuOpen = !fsDanmakuOpen; if (fsDanmakuOpen) pad = false"
                >
                  发弹幕
                </button>
                <button
                  type="button"
                  class="fs-hud-btn fs-exit"
                  aria-label="退出全屏"
                  @click="fsHudCollapsed = false; exitFullscreen()"
                >
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                    <path d="M8 3v3a2 2 0 0 1-2 2H3M21 8h-3a2 2 0 0 1-2-2V3M3 16h3a2 2 0 0 1 2 2v3M16 21v-3a2 2 0 0 1 2-2h3" />
                  </svg>
                  <span>退出全屏</span>
                </button>
              </template>
            </div>

            <div
              ref="viewportRef"
              class="stage"
              :class="{ magnified: zoom > 1, pinching: isPinching, waiting: !frame }"
              :style="viewportStyle"
            >
              <div
                v-if="frame"
                class="picture"
                :style="frameBoxStyle"
                @wheel="onWheel"
              >
                <img
                  ref="imgRef"
                  :src="frame"
                  alt="共享屏幕"
                  draggable="false"
                  :class="{ control }"
                  @load="updateAspectRatio(width, height)"
                  @click="point($event, pointerMode)"
                  @contextmenu.prevent="point($event, 'right_click')"
                />
                <FullscreenButton v-if="!isFullscreen && zoom <= 1" @open="toggleFullscreen" />
                <svg
                  v-if="canInput && pad"
                  class="pad-pointer"
                  :style="{ left: cursor.x * 100 + '%', top: cursor.y * 100 + '%' }"
                  width="21"
                  height="26"
                  viewBox="0 0 21 26"
                  aria-hidden="true"
                >
                  <path d="M1 1L19 14H11L15 23L11 25L7 16L1 22Z" fill="#151518" stroke="white" stroke-width="1.7" stroke-linejoin="round" />
                </svg>
                <span
                  v-if="ripple"
                  :key="ripple.id"
                  class="tap-ripple"
                  :class="`is-${ripple.action}`"
                  :style="{ left: ripple.x + '%', top: ripple.y + '%' }"
                ></span>
              </div>

              <div v-else class="stage-waiting" role="status">
                <div class="wait-ring" aria-hidden="true"></div>
                <div class="wait-title">等待屏幕画面…</div>
                <div class="wait-sub">连接已建立，正在接收实时帧</div>
              </div>
            </div>

            <!-- 全屏内嵌悬浮弹幕输入条 -->
            <div v-if="isFullscreen && fsDanmakuOpen && canDanmaku" class="fs-float-drawer">
              <div class="fs-danmaku-row">
                <input
                  v-model="danmakuDraft"
                  maxlength="80"
                  autocomplete="off"
                  class="fs-danmaku-input"
                  placeholder="发送弹幕到对方右下角…"
                  aria-label="全屏弹幕内容"
                  @keydown.enter.prevent="!$event.isComposing && sendDanmaku()"
                />
                <button
                  type="button"
                  class="btn-primary fs-danmaku-send"
                  :disabled="!danmakuDraft.trim()"
                  @click="sendDanmaku"
                >
                  发送
                </button>
              </div>
              <div v-if="danmakuHint" class="fs-danmaku-hint" :class="{ err: danmakuHintErr }">{{ danmakuHint }}</div>
            </div>

            <!-- 全屏内嵌悬浮触控板 -->
            <div v-if="isFullscreen && canInput && pad" class="fs-float-drawer">
              <TouchPad :rotated="rotated" @move="move" @press="mouse" @scroll="mouse('scroll', $event)" />
            </div>
            <FullscreenButton v-if="frame && !isFullscreen && zoom > 1" @open="toggleFullscreen" />
          </div>
        </div>

        <!-- 画面下方精简辅助条 -->
        <div v-if="frame" class="guest-meta">
          <div class="meta-left">
            <button v-if="canInput" type="button" class="meta-btn" :aria-expanded="pad" @click="pad = !pad">
              <svg width="17" height="14" viewBox="0 0 24 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
                <rect x="1" y="1" width="22" height="18" rx="4" />
                <path d="M1 13h22M12 13v6" />
              </svg>
              <span>{{ pad ? '收起触控板' : '触控板' }}</span>
            </button>
            <button type="button" class="meta-btn" aria-label="切换画面放大倍数" :aria-pressed="zoom > 1" @click="cycleZoom">
              {{ zoomLabel }}
            </button>
            <template v-if="canInput">
              <button type="button" class="meta-btn" :class="{ active: pointerMode === 'double' }" @click="togglePointerMode('double')">
                {{ pointerMode === 'double' ? '双击开' : '双击' }}
              </button>
              <button type="button" class="meta-btn" :class="{ active: pointerMode === 'right_click' }" @click="togglePointerMode('right_click')">
                {{ pointerMode === 'right_click' ? '右键开' : '右键' }}
              </button>
              <button type="button" class="meta-btn" :aria-expanded="danmakuOpen" @click="danmakuOpen = !danmakuOpen">
                <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                  <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
                </svg>
                <span>弹幕</span>
              </button>
            </template>
          </div>

          <div class="meta-right">
            <span class="meta-status">{{ pointerLabel }}</span>
            <template v-if="canInput && !pad">
              <button type="button" class="meta-btn compact" aria-label="向上滚动" @click="mouse('scroll', 4)">滚↑</button>
              <button type="button" class="meta-btn compact" aria-label="向下滚动" @click="mouse('scroll', -4)">滚↓</button>
            </template>
          </div>
        </div>

        <!-- 触控板 -->
        <div v-if="canInput && pad && !isFullscreen" class="guest-pad-wrap">
          <TouchPad @move="move" @press="mouse" @scroll="mouse('scroll', $event)" />
        </div>

        <!-- 访客弹幕条（仅查看默认展开，键鼠控制通过上方「弹幕」按需展开） -->
        <div v-if="showDanmakuBar" class="danmaku-bar" role="group" aria-label="发送弹幕">
          <div class="danmaku-top">
            <div class="color-dots" role="radiogroup" aria-label="弹幕颜色">
              <button
                v-for="c in danmakuColors"
                :key="c.id"
                type="button"
                class="color-dot"
                :class="{ on: danmakuColor === c.id }"
                :style="{ '--swatch': c.hex }"
                :aria-label="c.label"
                :aria-checked="danmakuColor === c.id"
                role="radio"
                @click="danmakuColor = c.id"
              ></button>
            </div>
            <span class="danmaku-hint" :class="{ err: danmakuHintErr }" role="status">
              {{ danmakuHint || '弹幕将显示在对方屏幕右下角' }}
            </span>
          </div>

          <div class="danmaku-input-row">
            <div class="input-shell">
              <input
                v-model="danmakuDraft"
                maxlength="80"
                autocomplete="off"
                placeholder="发一条弹幕提醒对方…"
                aria-label="弹幕内容"
                @keydown.enter.prevent="!$event.isComposing && sendDanmaku()"
              />
            </div>
            <button
              type="button"
              class="btn-primary danmaku-send"
              :disabled="!danmakuDraft.trim()"
              @click="sendDanmaku"
            >
              发弹幕
            </button>
          </div>
        </div>

        <!-- 底部控制坞（仅键鼠控制模式展示） -->
        <div v-if="canInput" class="guest-dock">
          <div class="guest-keys">
            <button
              v-for="[key, label] in keys"
              :key="key"
              type="button"
              class="kbtn"
              @click="send({ type: 'input.keyboard', key })"
            >
              {{ label }}
            </button>
          </div>

          <form class="guest-form" @submit.prevent="typeText(false)">
            <div class="input-shell">
              <input
                maxlength="1000"
                v-model="draft"
                autocomplete="off"
                placeholder="输入文字到远程窗口…"
                aria-label="远程输入文字"
              />
            </div>
            <div class="form-btns">
              <button type="submit" class="btn-outline form-btn" :disabled="!draft">输入</button>
              <button type="button" class="btn-primary form-btn" :disabled="!draft" @click="typeText(true)">输入并回车</button>
            </div>
          </form>
        </div>
      </section>
    </main>
  </div>
</template>

<style scoped>
/* ===== 邀请 / 等待 / 结束页 ===== */
.invite-wrap {
  position: relative;
  min-height: 100dvh;
  display: grid;
  place-items: center;
  padding: max(24px, env(safe-area-inset-top)) 16px max(24px, env(safe-area-inset-bottom));
}

.theme-float {
  position: fixed;
  top: max(16px, env(safe-area-inset-top));
  right: 16px;
  height: 34px;
  padding: 0 12px;
  border-radius: 999px;
  background: var(--surface);
  box-shadow: var(--shadow-card);
  color: var(--muted);
  font-size: 12.5px;
  font-weight: 500;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  transition: color 0.16s var(--ease-apple), background-color 0.16s var(--ease-apple);
}

.theme-float:hover {
  color: var(--fg);
  background: var(--surface-secondary);
}

.invite {
  width: 100%;
  max-width: 400px;
  padding: 36px 28px 28px;
  border-radius: 24px;
  display: flex;
  flex-direction: column;
  align-items: center;
  text-align: center;
  gap: 14px;
}

.invite-emblem {
  width: 52px;
  height: 52px;
  border-radius: 15px;
  background: linear-gradient(180deg, #1b86f5 0%, #0071e3 100%);
  box-shadow: 0 6px 18px rgba(0, 113, 227, 0.28);
  color: #ffffff;
  display: grid;
  place-items: center;
  margin-bottom: 2px;
}

.invite-emblem.muted {
  background: var(--surface-secondary);
  box-shadow: none;
  color: var(--muted);
}

.invite-emblem.pulsing {
  animation: emblem-pulse 1.8s var(--ease-apple) infinite;
}

@keyframes emblem-pulse {
  0%, 100% { transform: scale(1); opacity: 1; }
  50% { transform: scale(0.95); opacity: 0.8; }
}

.status-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 11px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
}

.status-pill.accent {
  background: var(--accent-dim);
  color: var(--accent-text);
}

.status-pill.warn {
  background: var(--warn-dim);
  color: var(--warn-text);
}

.status-pill.danger {
  background: var(--danger-dim);
  color: var(--danger-text);
}

.status-pill.muted {
  background: var(--surface-secondary);
  color: var(--muted);
}

.invite h1 {
  font-family: var(--font-display);
  font-size: 22px;
  font-weight: 700;
  letter-spacing: -0.025em;
  color: var(--fg);
}

.invite-desc {
  font-size: 13.5px;
  color: var(--muted);
  line-height: 1.55;
  max-width: 300px;
  overflow-wrap: anywhere;
}

.invite-actions {
  width: 100%;
  margin-top: 6px;
}

.invite-btn {
  width: 100%;
  height: 44px;
  font-size: 15px;
}

.invite-foot {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--dim);
  margin-top: 6px;
  padding-top: 14px;
  border-top: 1px solid var(--separator);
  width: 100%;
  justify-content: center;
}

/* ===== 活跃会话顶栏 ===== */
.session-shell {
  min-height: 100dvh;
  display: flex;
  flex-direction: column;
}

.guest-header {
  position: sticky;
  top: 0;
  z-index: 30;
  background: var(--surface-glass);
  backdrop-filter: saturate(180%) blur(20px);
  -webkit-backdrop-filter: saturate(180%) blur(20px);
  border-bottom: 1px solid var(--separator);
  padding-top: env(safe-area-inset-top, 0px);
}

.guest-header-inner {
  max-width: 1440px;
  margin: 0 auto;
  height: 52px;
  padding: 0 max(16px, env(safe-area-inset-right)) 0 max(16px, env(safe-area-inset-left));
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.gh-left,
.gh-right {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.gh-right {
  flex-shrink: 0;
}

.brand-emblem {
  width: 26px;
  height: 26px;
  border-radius: 7px;
  background: linear-gradient(180deg, #1b86f5 0%, #0071e3 100%);
  box-shadow: 0 2px 6px rgba(0, 113, 227, 0.25);
  display: grid;
  place-items: center;
  flex-shrink: 0;
}

.gh-title {
  font-family: var(--font-display);
  font-size: 15.5px;
  font-weight: 600;
  letter-spacing: -0.02em;
  color: var(--fg);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.perm-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 9px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 600;
  white-space: nowrap;
  flex-shrink: 0;
}

.perm-pill.is-control {
  background: var(--accent-dim);
  color: var(--accent-text);
}

.perm-pill.is-view {
  background: var(--surface-secondary);
  color: var(--muted);
}

.exp-pill {
  font-size: 11.5px;
  font-weight: 500;
  color: var(--muted);
  background: var(--surface-secondary);
  padding: 4px 10px;
  border-radius: 999px;
  white-space: nowrap;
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

.leave-btn {
  height: 32px;
  padding: 0 12px;
  border-radius: 999px;
  background: var(--surface-secondary);
  color: var(--fg);
  font-size: 12.5px;
  font-weight: 600;
  white-space: nowrap;
  transition: background-color 0.16s var(--ease-apple), color 0.16s var(--ease-apple);
}

.leave-btn:hover {
  background: var(--danger-dim);
  color: var(--danger-text);
}

/* ===== 会话主画布卡片 ===== */
.guest-main {
  width: 100%;
  max-width: 1440px;
  margin: 0 auto;
  padding: 16px max(16px, env(safe-area-inset-right)) max(20px, env(safe-area-inset-bottom)) max(16px, env(safe-area-inset-left));
  flex: 1;
  display: flex;
  flex-direction: column;
}

.guest-stage {
  display: flex;
  flex-direction: column;
  overflow: hidden;
  min-width: 0;
}

.stage-wrap {
  padding: 12px 14px 0;
  display: flex;
}

.stage {
  position: relative;
  flex: 1;
  border-radius: var(--radius-lg);
  background: var(--stage-canvas);
  box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.08);
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  user-select: none;
  touch-action: pan-x pan-y;
  -webkit-touch-callout: none;
  -webkit-user-select: none;
}

.stage.pinching,
.stage.pinching img {
  touch-action: none;
}

.stage.waiting {
  min-height: 300px;
}

.stage.magnified {
  display: block;
  overflow: auto;
  min-height: 0;
  overscroll-behavior: contain;
  -webkit-overflow-scrolling: touch;
}

/* ===== 访客全屏影院播放层 ===== */
.stage-wrap.is-fullscreen {
  position: fixed;
  inset: 0;
  z-index: 85;
  overflow: hidden;
  padding: 0;
  width: 100vw;
  height: 100dvh;
  background: #000000;
  display: flex;
  flex-direction: column;
  overscroll-behavior: none;
}

.stage-wrap.is-fullscreen .stage {
  border-radius: 0;
  min-height: 0;
  width: 100%;
  height: 100%;
  background: #000000;
  overscroll-behavior: none;
}

.stage-wrap.is-fullscreen .stage:not(.magnified) .picture {
  max-width: 100%;
  max-height: 100%;
}

.stage-wrap.is-fullscreen .stage:not(.magnified) .picture img {
  width: 100%;
  height: 100%;
  max-width: 100%;
  max-height: 100%;
}

.fs-hud {
  position: absolute;
  top: max(12px, var(--fs-top));
  right: max(12px, var(--fs-right));
  z-index: 95;
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 5px 7px;
  border-radius: 999px;
  background: rgba(28, 28, 30, 0.78);
  backdrop-filter: saturate(180%) blur(20px);
  -webkit-backdrop-filter: saturate(180%) blur(20px);
  border: 1px solid rgba(255, 255, 255, 0.14);
  box-shadow: 0 8px 28px rgba(0, 0, 0, 0.45);
  max-width: calc(100% - 24px - var(--fs-left) - var(--fs-right));
  overflow-x: auto;
  scrollbar-width: none;
}

.fs-hud.collapsed {
  padding: 4px;
  background: rgba(28, 28, 30, 0.58);
}

.fs-hud::-webkit-scrollbar {
  display: none;
}

.fs-collapse-btn {
  width: 32px;
  padding: 0;
  background: rgba(255, 255, 255, 0.08);
}

.fs-expand-pill {
  height: 32px;
  padding: 0 10px;
  gap: 5px;
  background: rgba(255, 255, 255, 0.14);
}

.fs-title-tag {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 0 8px 0 6px;
  color: rgba(245, 245, 247, 0.88);
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
}

.fs-hud-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  height: 32px;
  padding: 0 11px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.12);
  color: #f5f5f7;
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
  flex-shrink: 0;
  transition: background-color 0.15s var(--ease-apple);
}

.fs-hud-btn:hover {
  background: rgba(255, 255, 255, 0.22);
}

.fs-hud-btn.on {
  background: var(--accent);
  color: #ffffff;
}

.fs-hud-btn.fs-exit {
  background: rgba(255, 255, 255, 0.2);
}

.fs-float-drawer {
  position: absolute;
  left: max(12px, var(--fs-left));
  right: max(12px, var(--fs-right));
  bottom: max(12px, var(--fs-bottom));
  z-index: 94;
  max-width: 520px;
  margin: 0 auto;
  border-radius: var(--radius-lg);
  background: rgba(28, 28, 30, 0.86);
  backdrop-filter: saturate(180%) blur(20px);
  -webkit-backdrop-filter: saturate(180%) blur(20px);
  padding: 10px;
  border: 1px solid rgba(255, 255, 255, 0.14);
}

.fs-danmaku-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.fs-danmaku-input {
  flex: 1;
  min-width: 0;
  height: 40px;
  padding: 0 14px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.12);
  color: #f5f5f7;
  font-size: 16px;
}

.fs-danmaku-input::placeholder {
  color: rgba(235, 235, 245, 0.58);
}

.fs-danmaku-send {
  height: 40px;
  padding: 0 16px;
  flex-shrink: 0;
}

.fs-danmaku-hint {
  margin-top: 6px;
  padding: 0 6px;
  font-size: 12px;
  color: rgba(235, 235, 245, 0.78);
}

.fs-danmaku-hint.err {
  color: #ff6961;
}

@media (max-width: 560px) {
  .fs-title-tag {
    display: none;
  }
}

.picture {
  position: relative;
  display: inline-flex;
  max-width: 100%;
  max-height: 70dvh;
  line-height: 0;
}

.stage.magnified .picture {
  display: block;
  max-width: none;
  max-height: none;
}

.picture img {
  display: block;
  max-width: 100%;
  max-height: 70dvh;
  width: auto;
  height: auto;
  user-select: none;
  -webkit-touch-callout: none;
}

.picture img.control {
  cursor: crosshair;
  max-height: 60dvh;
}

.stage.magnified .picture img {
  max-height: none;
  width: 100%;
}

.pad-pointer {
  position: absolute;
  pointer-events: none;
  transform: translate(-1px, -1px);
  filter: drop-shadow(0 1px 2px rgba(0, 0, 0, 0.5));
}

.tap-ripple {
  position: absolute;
  width: 24px;
  height: 24px;
  margin-left: -12px;
  margin-top: -12px;
  border-radius: 50%;
  border: 2px solid #409cff;
  background: rgba(64, 156, 255, 0.16);
  pointer-events: none;
  animation: guest-pop 0.36s var(--ease-apple) forwards;
}

.tap-ripple.is-right_click {
  border-color: #ff9f0a;
  background: rgba(255, 159, 10, 0.2);
}

.tap-ripple.is-double {
  border-color: #30d158;
  background: rgba(48, 209, 88, 0.14);
}

.tap-ripple.is-double::after {
  content: '';
  position: absolute;
  inset: -4px;
  border-radius: 50%;
  border: 1.5px solid #30d158;
  animation: guest-pop 0.42s 0.06s var(--ease-apple) forwards;
}

@keyframes guest-pop {
  from { transform: scale(0.35); opacity: 1; }
  to { transform: scale(1.65); opacity: 0; }
}

.stage-waiting {
  padding: 40px 20px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  color: #aeaeb2;
  text-align: center;
}

.wait-ring {
  width: 30px;
  height: 30px;
  border-radius: 50%;
  border: 2.5px solid rgba(255, 255, 255, 0.16);
  border-top-color: #409cff;
  animation: guest-spin 0.9s linear infinite;
}

@keyframes guest-spin {
  to { transform: rotate(360deg); }
}

.wait-title {
  font-size: 15px;
  font-weight: 600;
  color: #f5f5f7;
}

.wait-sub {
  font-size: 12.5px;
  color: #98989d;
}

/* ===== 屏幕下方辅助工具条 ===== */
.guest-meta {
  padding: 10px 14px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.meta-left,
.meta-right {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.meta-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  height: 34px;
  padding: 0 11px;
  border-radius: 10px;
  background: var(--surface-secondary);
  color: var(--fg);
  font-size: 12.5px;
  font-weight: 600;
  white-space: nowrap;
  transition: background-color 0.15s var(--ease-apple), color 0.15s var(--ease-apple);
}

.meta-btn:hover {
  background: var(--surface-tertiary);
}

.meta-btn[aria-expanded='true'],
.meta-btn[aria-pressed='true'],
.meta-btn.active {
  background: var(--accent-dim);
  color: var(--accent-text);
}

.meta-btn.compact {
  padding: 0 9px;
  font-size: 12px;
}

.meta-status {
  font-size: 12px;
  color: var(--muted);
  padding-inline: 2px;
}

.guest-pad-wrap {
  padding: 0 14px 10px;
}

/* ===== 访客弹幕条 ===== */
.danmaku-bar {
  padding: 10px 14px 12px;
  border-top: 1px solid var(--separator);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.danmaku-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.color-dots {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.color-dot {
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: var(--swatch);
  border: 1.5px solid var(--separator-strong);
  transition: transform 0.14s var(--ease-apple), box-shadow 0.14s var(--ease-apple);
}

.color-dot.on {
  transform: scale(1.12);
  border-color: var(--accent);
  box-shadow: 0 0 0 2.5px var(--accent-ring);
}

.danmaku-hint {
  font-size: 12px;
  color: var(--muted);
}

.danmaku-hint.err {
  color: var(--danger-text);
  font-weight: 500;
}

.danmaku-input-row {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.danmaku-send {
  height: 44px;
  padding: 0 18px;
  font-size: 13.5px;
  white-space: nowrap;
  flex-shrink: 0;
}

/* ===== 键鼠控制坞 ===== */
.guest-dock {
  padding: 10px 14px 14px;
  border-top: 1px solid var(--separator);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.guest-keys {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 6px;
}

.kbtn {
  height: 36px;
  border-radius: 9px;
  background: var(--surface-secondary);
  box-shadow: var(--shadow-key);
  color: var(--fg);
  font-size: 12.5px;
  font-weight: 500;
  white-space: nowrap;
  transition: background-color 0.14s var(--ease-apple), transform 0.1s var(--ease-apple);
}

.kbtn:hover {
  background: var(--surface-tertiary);
}

.kbtn:active {
  transform: translateY(1px);
}

.guest-form {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.input-shell {
  flex: 1;
  min-width: 0;
  height: 44px;
  border-radius: 22px;
  background: var(--input-bg);
  border: 1px solid transparent;
  padding: 0 16px;
  display: flex;
  align-items: center;
  transition: background-color 0.16s var(--ease-apple), border-color 0.16s var(--ease-apple), box-shadow 0.16s var(--ease-apple);
}

.input-shell:focus-within {
  background: var(--input-focus-bg);
  border-color: var(--accent);
  box-shadow: 0 0 0 3.5px var(--accent-ring);
}

.input-shell input {
  width: 100%;
  min-width: 0;
  font-size: 16px;
  color: var(--fg);
}

.input-shell input::placeholder {
  color: var(--dim);
  opacity: 1;
}

.input-shell input:focus {
  outline: none;
}

.form-btns {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.form-btn {
  height: 44px;
  padding: 0 16px;
  font-size: 13.5px;
  white-space: nowrap;
}

@media (max-width: 640px) {
  .guest-header-inner {
    height: 48px;
    padding: 0 max(12px, env(safe-area-inset-right)) 0 max(12px, env(safe-area-inset-left));
  }

  .exp-pill {
    display: none;
  }

  .guest-main {
    padding: 10px max(10px, env(safe-area-inset-right)) max(14px, env(safe-area-inset-bottom)) max(10px, env(safe-area-inset-left));
  }

  .stage-wrap {
    padding: 10px 10px 0;
  }

  .stage.waiting {
    min-height: clamp(200px, 52vw, 290px);
  }

  .guest-meta {
    padding: 8px 10px;
  }

  .meta-right {
    width: 100%;
    justify-content: space-between;
  }

  .meta-status {
    margin-right: auto;
  }

  .meta-btn {
    height: 38px;
    padding: 0 10px;
  }

  .guest-pad-wrap {
    padding: 0 10px 8px;
  }

  .danmaku-bar {
    padding: 10px;
  }

  .guest-dock {
    padding: 10px;
  }

  .kbtn {
    height: 38px;
  }

  .guest-form {
    flex-direction: column;
    align-items: stretch;
  }

  .form-btns {
    display: grid;
    grid-template-columns: 1fr 1.35fr;
  }
}
</style>
