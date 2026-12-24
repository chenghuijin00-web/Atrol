<template>
  <section class="panel-surface dev-panel">
    <div class="panel-head">
      <div>
        <h2 class="panel-title">在线设备</h2>
        <div class="panel-sub">{{ username }} · {{ onlineCount }}/{{ devices.length }} 台在线，轻点切换屏幕</div>
      </div>
      <button type="button" class="pair-btn" @click="generatePairing" :disabled="pairingLoading">
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true">
          <path d="M12 5v14M5 12h14" />
        </svg>
        <span>配对电脑</span>
      </button>
    </div>

    <!-- Apple 接力风格一次性 6 位配对码面板 -->
    <div v-if="pairing" class="pair-box">
      <div class="pair-top">
        <span class="pair-desc">在要添加的电脑上配对</span>
        <div class="pair-top-right">
          <span class="pair-timer mono">{{ countdownText }}</span>
          <button type="button" class="pair-close" @click="closePairing">收起</button>
        </div>
      </div>
      <div class="pair-code mono">{{ pairing.code.slice(0, 3) }} {{ pairing.code.slice(3) }}</div>
      <div class="addresses" role="group" aria-label="目标电脑位置">
        <button v-for="choice in locations" :key="choice.url" :aria-pressed="choice.url === address"
          @click="address = choice.url">{{ choice.label }}</button>
      </div>
      <code class="address">{{ address }}</code>
      <div class="pair-help">
        <a href="/api/devices/agent.zip" download>下载 Windows 电脑端</a>
        · 需已安装 Freefall。解压后双击 pair-agent.cmd，输入上方地址和配对码。
        <span v-if="address.startsWith('https://')">临时公网地址变化后需重新配对，长期使用建议固定域名。</span>
      </div>
      <div class="pair-cmd">
        <code class="mono">{{ command }}</code>
        <button type="button" class="copy-btn" :disabled="!remainingSec" @click="copyCommand">复制命令</button>
      </div>
    </div>

    <!-- 空态引导 -->
    <div v-if="devices.length === 0" class="empty-box">
      <div class="empty-title">尚未绑定电脑</div>
      <div class="empty-sub">点击右上角「配对电脑」生成 6 位配对码，在任意电脑运行一条命令即可上线。</div>
    </div>

    <!-- Apple Inset Grouped 风格设备列表 -->
    <div v-else class="device-list" role="list">
      <div
        v-for="dev in devices"
        :key="dev.id"
        role="listitem"
        class="device-row"
        :class="{ active: dev.id === activeDeviceId, offline: dev.status === 'offline' }"
        @click="renamingId !== dev.id && $emit('select', dev.id)"
      >
        <div class="dev-left">
          <span class="dot" :class="dev.status"></span>
          <div class="dev-text">
            <!-- 内联重命名输入框 -->
            <div v-if="renamingId === dev.id" class="rename-row" @click.stop>
              <input
                v-model="renameDraft"
                class="field-input rename-input"
                type="text"
                maxlength="64"
                aria-label="设备名称"
                @keydown.enter.prevent="commitRename(dev)"
                @keydown.esc.prevent="renamingId = null"
              />
              <button class="inline-act ok" type="button" @click="commitRename(dev)">保存</button>
              <button class="inline-act" type="button" @click="renamingId = null">取消</button>
            </div>
            <template v-else>
              <div class="dev-name-line">
                <span class="dev-name">{{ dev.name }}</span>
                <span class="dev-os">{{ dev.os_type }}</span>
              </div>
              <div class="dev-info">
                <template v-if="dev.approval">等待审批 · {{ dev.approval.reason }}</template>
                <template v-else-if="dev.status === 'busy'">
                  AI 执行中 · {{ dev.active_task_summary || '正在运行' }}
                </template>
                <template v-else-if="dev.status === 'online'">
                  在线空闲 · {{ formatDisplays(dev)
                  }}<template v-if="(dev.viewer_count || 0) > 0">
                    · {{ dev.viewer_count }} 人正在{{ (dev.controller_count || 0) > 0 ? '看/控' : '查看' }}
                  </template>
                </template>
                <template v-else-if="dev.status === 'locked'">
                  系统锁屏或无画面 · 需在电脑解锁
                </template>
                <template v-else>
                  离线 · {{ formatLastSeen(dev.last_seen_at) }}
                </template>
              </div>
            </template>
          </div>
        </div>

        <div v-if="renamingId !== dev.id" class="dev-right" @click.stop>
          <span class="mini-pill mono">
            {{ dev.status === 'offline' ? '离线' : dev.latency_ms != null ? `${dev.latency_ms}ms` : '在线' }}
          </span>
          <template v-if="confirmRevokeId === dev.id">
            <button class="inline-act danger" type="button" @click="commitRevoke(dev)">确认解绑</button>
            <button class="inline-act" type="button" @click="confirmRevokeId = null">取消</button>
          </template>
          <template v-else>
            <button
              type="button"
              class="icon-btn"
              title="重命名"
              :aria-label="`重命名 ${dev.name}`"
              @click="startRename(dev)"
            >
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M12 20h9" />
                <path d="M16.5 3.5a2.12 2.12 0 1 1 3 3L7 19l-4 1 1-4Z" />
              </svg>
            </button>
            <button
              type="button"
              class="icon-btn danger"
              title="解绑并吊销授权"
              :aria-label="`解绑 ${dev.name}`"
              @click="askRevoke(dev)"
            >
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M3 6h18" />
                <path d="M8 6V4h8v2" />
                <path d="M19 6l-1 14H6L5 6" />
              </svg>
            </button>
          </template>
        </div>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { api, type DeviceDTO, type PairingCreateResponse } from '../api/client'

const props = defineProps<{
  username: string
  devices: DeviceDTO[]
  activeDeviceId: string
}>()

const emit = defineEmits<{
  (e: 'select', deviceId: string): void
  (e: 'refresh'): void
  (e: 'toast', message: string): void
}>()

const pairing = ref<PairingCreateResponse | null>(null)
const pairingLoading = ref(false)
const locations = ref<{ label: string; url: string }[]>([])
const address = ref('')
const command = computed(() => pairing.value?.command_hint.replace(/--server "[^"]+"/, '--server "' + address.value + '"') || '')
const remainingSec = ref(0)
const renamingId = ref<string | null>(null)
const renameDraft = ref('')
const confirmRevokeId = ref<string | null>(null)

let countdownTimer: number | null = null
let revokeResetTimer: number | null = null

const onlineCount = computed(() => props.devices.filter((d) => d.status !== 'offline').length)

const countdownText = computed(() => {
  if (remainingSec.value <= 0) return '已过期'
  const m = Math.floor(remainingSec.value / 60)
  const s = remainingSec.value % 60
  return `${m}:${String(s).padStart(2, '0')}`
})

// 新设备配对成功自动收起配对码面板
watch(
  () => props.devices.length,
  (nextLen, prevLen) => {
    if (pairing.value && nextLen > prevLen) {
      closePairing()
      emit('toast', '新电脑配对成功！')
    }
  }
)

onBeforeUnmount(() => {
  clearCountdown()
  if (revokeResetTimer) window.clearTimeout(revokeResetTimer)
})

function clearCountdown() {
  if (countdownTimer) {
    window.clearInterval(countdownTimer)
    countdownTimer = null
  }
}

function closePairing() {
  clearCountdown()
  pairing.value = null
  remainingSec.value = 0
}

function formatDisplays(dev: DeviceDTO): string {
  if (!dev.displays.length) return '等待屏幕信息'
  if (dev.displays.length === 1) return dev.displays[0].label || `${dev.displays[0].width}×${dev.displays[0].height}`
  return `${dev.displays.length} 块屏幕`
}

function formatLastSeen(ts: number | null): string {
  if (!ts) return '尚未上线'
  const diff = Math.max(0, Math.floor(Date.now() / 1000 - ts))
  if (diff < 60) return `${diff} 秒前`
  if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`
  return `${Math.floor(diff / 3600)} 小时前`
}

async function generatePairing() {
  pairingLoading.value = true
  try {
    const [res, access] = await Promise.all([api.createPairing(), api.getNetworkAccess().catch(() => null)])
    const urls = [{ label: ['localhost','127.0.0.1'].includes(location.hostname) ? '本机' : '当前地址', url: location.origin }]
    if (access?.lan_url) urls.push({ label: '同一局域网', url: access.lan_url })
    if (access?.public_url) urls.push({ label: '异地电脑', url: access.public_url })
    locations.value = urls.filter((v,i) => /^https?:\/\/[a-zA-Z0-9._-]+(:\d{1,5})?$/.test(v.url) && urls.findIndex(u => u.url === v.url) === i)
    address.value = locations.value[0]?.url || location.origin
    pairing.value = res
    clearCountdown()
    const syncRemaining = () => {
      remainingSec.value = Math.max(0, Math.ceil(res.expires_at - Date.now() / 1000))
      if (remainingSec.value <= 0) clearCountdown()
    }
    syncRemaining()
    countdownTimer = window.setInterval(syncRemaining, 1000)
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '生成配对码失败')
  } finally {
    pairingLoading.value = false
  }
}

async function copyCommand() {
  if (!pairing.value) return
  try {
    await navigator.clipboard.writeText(command.value)
    emit('toast', '配对命令已复制到剪贴板')
  } catch {
    emit('toast', '请手动复制上方配对命令')
  }
}

function startRename(dev: DeviceDTO) {
  confirmRevokeId.value = null
  renamingId.value = dev.id
  renameDraft.value = dev.name
}

async function commitRename(dev: DeviceDTO) {
  const next = renameDraft.value.trim()
  renamingId.value = null
  if (!next || next === dev.name) return
  try {
    await api.updateDevice(dev.id, { name: next })
    emit('refresh')
    emit('toast', `已重命名为「${next}」`)
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '重命名失败')
  }
}

function askRevoke(dev: DeviceDTO) {
  renamingId.value = null
  confirmRevokeId.value = dev.id
  if (revokeResetTimer) window.clearTimeout(revokeResetTimer)
  revokeResetTimer = window.setTimeout(() => {
    confirmRevokeId.value = null
  }, 4500)
}

async function commitRevoke(dev: DeviceDTO) {
  confirmRevokeId.value = null
  try {
    await api.revokeDevice(dev.id)
    emit('refresh')
    emit('toast', `已解绑并吊销「${dev.name}」`)
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '解绑失败')
  }
}

defineExpose({ generatePairing })
</script>

<style scoped>
.dev-panel {
  padding: 18px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.panel-title {
  font-family: var(--font-display);
  font-size: 16px;
  font-weight: 600;
  letter-spacing: -0.02em;
  color: var(--fg);
}

.panel-sub {
  font-size: 12px;
  color: var(--muted);
  margin-top: 2px;
}

.pair-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 32px;
  font-size: 12.5px;
  font-weight: 600;
  padding: 0 13px;
  border-radius: 999px;
  background: var(--accent-dim);
  color: var(--accent-text);
  flex-shrink: 0;
  transition: background-color 0.16s var(--ease-apple), color 0.16s var(--ease-apple), transform 0.12s var(--ease-apple);
}

.pair-btn:hover:not(:disabled) {
  background: var(--accent);
  color: #ffffff;
}

.pair-btn:active:not(:disabled) {
  transform: scale(0.97);
}

.pair-box {
  background: var(--surface-secondary);
  border-radius: var(--radius-lg);
  padding: 14px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.pair-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
}

.pair-desc {
  color: var(--muted);
}

.pair-top-right {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.pair-timer {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--accent-text);
  background: var(--accent-dim);
  padding: 2px 8px;
  border-radius: 999px;
}

.pair-close {
  color: var(--muted);
  font-size: 12px;
  font-weight: 500;
}

.pair-close:hover {
  color: var(--fg);
}

.pair-code {
  font-size: 28px;
  font-weight: 700;
  letter-spacing: 0.16em;
  color: var(--fg);
  text-align: center;
  padding: 4px 0;
}

.pair-cmd {
  display: flex;
  align-items: center;
  gap: 8px;
  background: var(--surface);
  padding: 8px 10px;
  border-radius: 10px;
}

.pair-cmd code {
  font-size: 11.5px;
  color: var(--muted);
  overflow-x: auto;
  white-space: nowrap;
  flex: 1;
}

.copy-btn {
  font-size: 12px;
  font-weight: 600;
  color: var(--accent-text);
  background: var(--accent-dim);
  padding: 4px 10px;
  border-radius: 999px;
  flex-shrink: 0;
}

.copy-btn:hover {
  background: var(--accent);
  color: #ffffff;
}

.empty-box {
  padding: 18px 14px;
  border-radius: var(--radius-lg);
  background: var(--surface-secondary);
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.empty-title {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--fg);
}

.empty-sub {
  font-size: 12.5px;
  color: var(--muted);
  line-height: 1.5;
}

.device-list {
  display: flex;
  flex-direction: column;
  background: var(--surface-secondary);
  border-radius: var(--radius-lg);
  overflow: hidden;
}

.device-row {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 12px 13px;
  cursor: pointer;
  transition: background-color 0.16s var(--ease-apple);
}

.device-row + .device-row::before {
  content: '';
  position: absolute;
  top: 0;
  left: 30px;
  right: 13px;
  height: 1px;
  background: var(--separator);
}

.device-row:hover {
  background: var(--surface-hover);
}

.device-row.active {
  background: var(--accent-dim);
}

.device-row.active .dev-os,
.device-row.active .dev-info {
  color: var(--accent-ink-sub);
}

.device-row.offline .dev-name {
  color: var(--muted);
}

.dev-left {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  flex: 1;
}

.dev-text {
  min-width: 0;
  flex: 1;
}

.dev-name-line {
  display: flex;
  align-items: baseline;
  gap: 6px;
  min-width: 0;
}

.dev-name {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--fg);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.dev-os {
  font-size: 11.5px;
  color: var(--muted);
  flex-shrink: 0;
}

.dev-info {
  font-size: 12px;
  color: var(--muted);
  margin-top: 2px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.rename-row {
  display: flex;
  align-items: center;
  gap: 6px;
}

.rename-input {
  height: 34px;
  padding: 0 10px;
  background: var(--surface);
  flex: 1;
  min-width: 80px;
}

.inline-act {
  font-size: 12px;
  font-weight: 600;
  padding: 5px 10px;
  border-radius: 999px;
  background: var(--surface);
  color: var(--muted);
  flex-shrink: 0;
}

.inline-act.ok {
  background: var(--accent);
  color: #ffffff;
}

.inline-act.danger {
  background: var(--danger);
  color: #ffffff;
}

.dev-right {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.mini-pill {
  font-size: 11.5px;
  font-weight: 500;
  padding: 3px 9px;
  border-radius: 999px;
  background: var(--surface);
  color: var(--muted);
}

.device-row.active .mini-pill {
  background: var(--surface);
  color: var(--accent-text);
}

.icon-btn {
  width: 30px;
  height: 30px;
  border-radius: 999px;
  display: grid;
  place-items: center;
  color: var(--muted);
  transition: background-color 0.14s var(--ease-apple), color 0.14s var(--ease-apple);
}

.icon-btn:hover {
  background: var(--surface);
  color: var(--fg);
}

.icon-btn.danger:hover {
  background: var(--danger-dim);
  color: var(--danger-text);
}

@media (max-width: 860px), (pointer: coarse) and (max-height: 500px) and (max-width: 1024px) {
  .icon-btn {
    width: 36px;
    height: 36px;
  }
}
.addresses {
  display: flex;
  padding: 2.5px;
  gap: 2px;
  background: var(--fill-track);
  border-radius: 999px;
}

.addresses button {
  flex: 1;
  background: transparent;
  color: var(--muted);
  min-height: 32px;
  padding: 0 10px;
  border-radius: 999px;
  font-size: 12.5px;
  font-weight: 500;
  transition: background-color 0.16s var(--ease-apple), color 0.16s var(--ease-apple), box-shadow 0.16s var(--ease-apple);
}

.addresses button[aria-pressed='true'] {
  color: var(--fg);
  background: var(--fill-pill);
  font-weight: 600;
  box-shadow: var(--shadow-seg);
}

.address {
  overflow-wrap: anywhere;
  font-size: 12px;
  color: var(--fg);
  background: var(--surface);
  padding: 7px 10px;
  border-radius: 9px;
}

.pair-help {
  line-height: 1.6;
  font-size: 12.5px;
  color: var(--muted);
}

.pair-help a {
  color: var(--accent-text);
  font-weight: 600;
}

.pair-help a:hover {
  text-decoration: underline;
  text-underline-offset: 2px;
}

.pair-help span {
  display: block;
  margin-top: 2px;
}

.copy-btn {
  min-height: 34px;
}
</style>
