<template>
  <div class="access-anchor">
    <button
      class="access-pill"
      :class="{ online: info?.status === 'online', starting: info?.status === 'starting' }"
      type="button"
      @click="toggleOpen"
    >
      <span class="dot" :class="pillDotClass"></span>
      <span>{{ pillLabel }}</span>
    </button>

    <div v-if="open" class="access-backdrop" @click="open = false"></div>

    <div v-if="open" class="access-card panel-surface">
      <div class="ac-head">
        <div>
          <div class="ac-title">手机远程访问入口</div>
          <div class="ac-sub">
            {{ info?.register_closed ? '公开注册已关闭，本人登录需账号，访客凭限时链接进入' : '提示：建议设置 FFR_ALLOW_REGISTER=0' }}
          </div>
        </div>
        <button class="ac-close" type="button" aria-label="关闭" @click="open = false">×</button>
      </div>

      <div v-if="local" class="tabs">
        <button type="button" :class="{ chosen: !sharing }" @click="sharing = false">本人登录</button>
        <button type="button" :class="{ chosen: sharing }" @click="sharing = true">访客分享</button>
      </div>
      <SharePanel v-if="sharing" :device="device" :display-id="displayId" :online="activeIsPublic"
        @enable="enablePublic" :busy="busy" @toast="emit('toast', $event)" />
      <template v-else>
      <!-- 主链接与二维码区（优先公网 HTTPS，未开公网则显示局域网） -->
      <div class="ac-main">
        <div class="qr-box">
          <img v-if="qrDataUrl" :src="qrDataUrl" alt="手机扫码入口" class="qr-img" />
          <div v-else class="qr-placeholder">生成中…</div>
        </div>

        <div class="ac-meta">
          <div class="ac-badge-row">
            <span class="ac-tag" :class="activeIsPublic ? 'pub' : 'lan'">
              {{ activeIsPublic ? '公网 HTTPS · 5G/语音可用' : '同 Wi-Fi 局域网' }}
            </span>
            <span v-if="info?.status === 'starting'" class="ac-starting">通道建立中…</span>
          </div>

          <div class="ac-url mono">{{ activeUrl || '正在获取地址…' }}</div>

          <div class="ac-actions">
            <button class="btn-primary ac-btn" type="button" :disabled="!activeUrl" @click="copyUrl(activeUrl)">
              复制链接
            </button>
            <button
              v-if="info?.status !== 'online' && info?.available"
              class="btn-outline ac-btn"
              type="button"
              :disabled="busy"
              @click="enablePublic"
            >
              {{ busy ? '开启中…' : '开启公网' }}
            </button>
            <span v-else-if="info?.external" class="ext-note">外部隧道托管</span>
            <button
              v-else-if="info?.status === 'online'"
              class="btn-outline ac-btn"
              type="button"
              :disabled="busy"
              @click="disablePublic"
            >
              关闭公网
            </button>
          </div>
        </div>
      </div>

      <div v-if="info?.error_message" class="ac-err">{{ info.error_message }}</div>

      <!-- 备用局域网地址 -->
      <div v-if="activeIsPublic && info?.lan_url" class="ac-lan-row">
        <span class="ac-lan-label">局域网直连</span>
        <code class="mono ac-lan-url">{{ info.lan_url }}</code>
        <button class="ac-lan-copy" type="button" @click="copyUrl(info.lan_url)">复制</button>
      </div>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import QRCode from 'qrcode'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import SharePanel from './SharePanel.vue'
import { api, type DeviceDTO, type NetworkAccessDTO } from '../api/client'

const emit = defineEmits<{ (e: 'toast', message: string): void }>()

defineProps<{ device: DeviceDTO | null; displayId: number }>()
const local = ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname)
const sharing = ref(false)
const open = ref(false)
const busy = ref(false)
const info = ref<NetworkAccessDTO | null>(null)
const qrDataUrl = ref('')

let pollTimer: number | null = null

const activeIsPublic = computed(() => Boolean(info.value?.public_url && info.value?.status === 'online'))
const activeUrl = computed(() => (activeIsPublic.value ? info.value!.public_url : info.value?.lan_url || ''))

const pillDotClass = computed(() => {
  if (info.value?.status === 'online') return 'online'
  if (info.value?.status === 'starting') return 'busy'
  return 'offline'
})

const pillLabel = computed(() => {
  if (info.value?.status === 'online') return '手机公网'
  if (info.value?.status === 'starting') return '公网启动中'
  return '手机远程'
})

watch(activeUrl, async (url) => {
  if (!url) {
    qrDataUrl.value = ''
    return
  }
  try {
    qrDataUrl.value = await QRCode.toDataURL(url, {
      width: 176,
      margin: 1,
      color: { dark: '#1d1d1f', light: '#ffffff' },
    })
  } catch {
    qrDataUrl.value = ''
  }
})

onMounted(() => {
  void refreshAccess()
})

onBeforeUnmount(() => {
  stopPolling()
})

function stopPolling() {
  if (pollTimer) {
    window.clearInterval(pollTimer)
    pollTimer = null
  }
}

async function refreshAccess() {
  try {
    info.value = await api.getNetworkAccess()
    if (info.value.status === 'starting') {
      if (!pollTimer) {
        pollTimer = window.setInterval(() => {
          void refreshAccess()
        }, 1800)
      }
    } else {
      stopPolling()
    }
  } catch {
    stopPolling()
  }
}

async function toggleOpen() {
  open.value = !open.value
  if (open.value) {
    await refreshAccess()
  }
}

async function enablePublic() {
  busy.value = true
  try {
    info.value = await api.startPublicTunnel()
    if (info.value.status === 'online') {
      emit('toast', '手机公网 HTTPS 已就绪，扫码或复制链接即可远程控制')
    } else if (info.value.status === 'starting') {
      emit('toast', '公网通道正在建立，请稍候几秒')
      void refreshAccess()
    } else if (info.value.error_message) {
      emit('toast', info.value.error_message)
    }
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '开启公网失败')
  } finally {
    busy.value = false
  }
}

async function disablePublic() {
  busy.value = true
  try {
    info.value = await api.stopPublicTunnel()
    emit('toast', '已关闭公网通道，目前仅限本机和局域网访问')
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '关闭失败')
  } finally {
    busy.value = false
  }
}

async function copyUrl(url: string) {
  if (!url) return
  try {
    await navigator.clipboard.writeText(url)
    emit('toast', '手机访问链接已复制')
  } catch {
    emit('toast', '请手动复制上方链接')
  }
}
</script>

<style scoped>
.access-anchor {
  position: relative;
}

.access-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 30px;
  padding: 0 11px;
  border-radius: 999px;
  background: var(--surface-secondary);
  border: 1px solid var(--separator);
  font-size: 12px;
  font-weight: 600;
  color: var(--fg);
  white-space: nowrap;
  transition: background 0.16s var(--ease-apple), border-color 0.16s var(--ease-apple);
}

.access-pill:hover {
  background: var(--surface-tertiary);
}

.access-pill.online {
  border-color: transparent;
  background: var(--ok-dim);
  color: var(--ok-text);
}

.access-pill.starting {
  border-color: transparent;
  background: var(--warn-dim);
  color: var(--warn-text);
}

.access-backdrop {
  position: fixed;
  inset: 0;
  z-index: 50;
}

.tabs {
  display: flex;
  padding: 3px;
  gap: 2px;
  background: var(--fill-track);
  border-radius: 999px;
}

.tabs button {
  flex: 1;
  height: 32px;
  border-radius: 999px;
  font-size: 12.5px;
  font-weight: 500;
  color: var(--muted);
  transition: background-color 0.18s var(--ease-apple), color 0.18s var(--ease-apple), box-shadow 0.18s var(--ease-apple);
}

.tabs .chosen {
  background: var(--fill-pill);
  color: var(--fg);
  font-weight: 600;
  box-shadow: var(--shadow-seg);
}

.access-card {
  position: absolute;
  top: calc(100% + 10px);
  right: 0;
  z-index: 60;
  width: min(396px, calc(100vw - 24px));
  max-height: calc(100dvh - 86px);
  overflow-y: auto;
  padding: 16px;
  background: var(--surface);
  border-radius: var(--radius-xl);
  box-shadow: var(--shadow-popover);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.access-card > * {
  flex-shrink: 0;
}

.ext-note {
  display: inline-flex;
  align-items: center;
  height: 32px;
  padding: 0 10px;
  border-radius: 999px;
  background: var(--surface-secondary);
  color: var(--muted);
  font-size: 11.5px;
  font-weight: 500;
}

.ac-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.ac-title {
  font-size: 14px;
  font-weight: 700;
  color: var(--fg);
}

.ac-sub {
  font-size: 11.5px;
  color: var(--muted);
  margin-top: 2px;
}

.ac-close {
  width: 26px;
  height: 26px;
  border-radius: 8px;
  color: var(--muted);
  font-size: 17px;
  display: grid;
  place-items: center;
}

.ac-close:hover {
  background: var(--surface-hover);
  color: var(--fg);
}

.ac-main {
  display: flex;
  align-items: center;
  gap: 12px;
}

.qr-box {
  width: 110px;
  height: 110px;
  border-radius: 12px;
  background: #ffffff;
  border: 1px solid var(--separator);
  padding: 6px;
  flex-shrink: 0;
  display: grid;
  place-items: center;
}

.qr-img {
  width: 100%;
  height: 100%;
  display: block;
}

.qr-placeholder {
  font-size: 11px;
  color: var(--muted);
}

.ac-meta {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.ac-badge-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.ac-tag {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
}

.ac-tag.pub {
  background: var(--ok-dim);
  color: var(--ok-text);
}

.ac-tag.lan {
  background: var(--accent-dim);
  color: var(--accent-text);
}

.ac-starting {
  font-size: 11px;
  color: var(--warn-text);
}

.ac-url {
  font-size: 11.5px;
  color: var(--fg);
  background: var(--input-bg);
  border: 1px solid var(--separator);
  border-radius: 9px;
  padding: 7px 9px;
  word-break: break-all;
}

.ac-actions {
  display: flex;
  gap: 7px;
  flex-wrap: wrap;
}

.ac-btn {
  height: 32px;
  padding: 0 12px;
  font-size: 12px;
}

.ac-err {
  font-size: 11.5px;
  color: var(--danger-text);
  background: var(--danger-dim);
  padding: 7px 10px;
  border-radius: 9px;
}

.ac-lan-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding-top: 9px;
  border-top: 1px solid var(--separator);
  font-size: 11.5px;
}

.ac-lan-label {
  color: var(--muted);
  flex-shrink: 0;
}

.ac-lan-url {
  color: var(--fg);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex: 1;
}

.ac-lan-copy {
  color: var(--accent-text);
  font-weight: 600;
  flex-shrink: 0;
}
</style>
