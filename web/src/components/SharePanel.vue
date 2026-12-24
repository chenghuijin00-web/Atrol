<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import QRCode from 'qrcode'
import { api, type DeviceDTO, type ShareInfo } from '../api/client'

const props = defineProps<{ device: DeviceDTO | null; displayId: number; online: boolean; busy: boolean }>()
const emit = defineEmits<{ enable: []; toast: [message: string] }>()
const screen = computed(() => props.device?.displays.find((d) => d.display_id === props.displayId))
const permission = ref<ShareInfo['permission']>('view')
const minutes = ref(15)
const links = ref<ShareInfo[]>([])
const created = ref<ShareInfo & { url: string }>()
const qr = ref('')
const error = ref('')
const pending = ref(false)
let poll = 0
let revision = 0
const label = (p: string) => (p === 'view' ? '仅查看' : '键鼠控制')
const until = (s: number) => new Date(s * 1000).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })

watch([() => props.device?.id, () => props.displayId], () => {
  created.value = undefined
  permission.value = 'view'
})

async function refresh() {
  const current = ++revision
  try {
    const items = await api.shares()
    if (current !== revision) return
    links.value = items
    if (!items.some((i) => i.id === created.value?.id)) created.value = undefined
  } catch (e) {
    if (current === revision) error.value = (e as Error).message
  }
}

onMounted(() => {
  void refresh()
  poll = window.setInterval(() => {
    if (!pending.value) void refresh()
  }, 4000)
})

onBeforeUnmount(() => window.clearInterval(poll))

async function change(id?: string) {
  if (pending.value) return
  ++revision
  pending.value = true
  error.value = ''
  try {
    if (id) {
      await api.revokeShare(id)
      if (created.value?.id === id) created.value = undefined
      emit('toast', '链接已撤销')
    } else if (props.device && screen.value) {
      const result = await api.createShare(props.device.id, props.displayId, permission.value, minutes.value)
      created.value = result
      qr.value = ''
      qr.value = await QRCode.toDataURL(result.url, {
        width: 176,
        margin: 1,
        color: { dark: '#1d1d1f', light: '#ffffff' },
      })
    }
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    await refresh()
    pending.value = false
  }
}

async function copy() {
  if (!created.value) return
  try {
    await navigator.clipboard.writeText(created.value.url)
    emit('toast', '访客链接已复制')
  } catch {
    error.value = '请选中链接手动复制'
  }
}
</script>

<template>
  <section class="share">
    <!-- 未开启公网提示 -->
    <div v-if="!online" class="empty-callout">
      <p>生成访客分享链接需要先开启公网 HTTPS 通道。</p>
      <button type="button" class="btn-primary full-btn" :disabled="busy" @click="emit('enable')">
        {{ busy ? '开启中…' : '开启公网' }}
      </button>
    </div>

    <!-- 已生成的分享结果（二维码 + 链接） -->
    <div v-else-if="created" class="created-box">
      <div class="created-head">
        <strong class="target-title">{{ created.name }}</strong>
        <span class="perm-badge" :class="created.permission === 'control' ? 'is-control' : 'is-view'">
          {{ label(created.permission) }} · {{ until(created.expires_at) }} 到期
        </span>
      </div>

      <div v-if="qr" class="qr-card">
        <img :src="qr" alt="访客扫码进入" />
      </div>

      <input
        readonly
        class="field-input url-input mono"
        aria-label="访客链接"
        :value="created.url"
        @focus="($event.target as HTMLInputElement).select()"
      />
      <p class="hint-line">关闭此窗口后不再显示完整链接，请及时复制或扫码。</p>

      <div class="btn-row">
        <button type="button" class="btn-primary grow-btn" @click="copy">复制访客链接</button>
        <button type="button" class="btn-outline" @click="created = undefined; permission = 'view'">再建一条</button>
      </div>
    </div>

    <!-- 创建分享配置表单 -->
    <div v-else-if="device && screen && ['online', 'busy'].includes(device.status)" class="create-box">
      <div class="target-pill">
        <span class="dot online"></span>
        <strong class="target-title">{{ device.name }}</strong>
        <span class="target-sep">·</span>
        <span class="target-screen">{{ screen.label }}</span>
      </div>

      <div class="field-grid">
        <label class="select-field">
          <span class="field-label">访客权限</span>
          <div class="select-wrap">
            <select aria-label="访客权限" v-model="permission" :disabled="pending">
              <option value="view">仅查看</option>
              <option value="control">键鼠控制</option>
            </select>
            <svg class="select-chevron" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="M6 9l6 6 6-6" />
            </svg>
          </div>
        </label>

        <label class="select-field">
          <span class="field-label">有效期</span>
          <div class="select-wrap">
            <select aria-label="有效期" v-model="minutes" :disabled="pending">
              <option v-for="m in [5, 15, 30, 60]" :key="m" :value="m">{{ m }} 分钟</option>
            </select>
            <svg class="select-chevron" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="M6 9l6 6 6-6" />
            </svg>
          </div>
        </label>
      </div>

      <div class="notice-box" :class="{ danger: permission === 'control' }">
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <template v-if="permission === 'control'">
            <path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z" />
            <line x1="12" y1="9" x2="12" y2="13" />
            <line x1="12" y1="17" x2="12.01" y2="17" />
          </template>
          <template v-else>
            <circle cx="12" cy="12" r="9" />
            <line x1="12" y1="16" x2="12" y2="12" />
            <line x1="12" y1="8" x2="12.01" y2="8" />
          </template>
        </svg>
        <div>
          <p>
            {{
              permission === 'control'
                ? '持链接者可操作整台电脑（含文件、窗口和已登录应用），请仅发给可信的人。'
                : '持链接者无需登录即可观看该屏幕并发送右下角桌面弹幕，请先隐藏隐私信息。'
            }}
          </p>
          <p class="notice-sub">单条链接同时限一人 · 到期或服务重启自动失效</p>
        </div>
      </div>

      <button type="button" class="btn-primary full-btn" :disabled="pending" @click="change()">
        生成{{ label(permission) }}链接
      </button>
    </div>

    <div v-else class="empty-callout">
      <p>请先选择已解锁的在线电脑和显示器。</p>
    </div>

    <p v-if="error" class="err-box" role="alert">{{ error }}</p>

    <!-- 有效分享列表 -->
    <div v-if="links.length" class="active-shares">
      <div class="section-head">
        <span>有效分享</span>
        <span class="count-pill mono">{{ links.length }}</span>
      </div>
      <div class="share-list">
        <div v-for="item in links" :key="item.id" class="share-row">
          <span class="dot" :class="item.connected ? 'online' : 'offline'"></span>
          <div class="share-info">
            <div class="share-name">{{ item.name }}</div>
            <div class="share-meta">
              <span>{{ label(item.permission) }}</span>
              <span>·</span>
              <span :class="{ live: item.connected }">{{ item.connected ? '连接中' : '无人连接' }}</span>
              <span>·</span>
              <span class="mono">{{ until(item.expires_at) }} 到期</span>
            </div>
          </div>
          <button type="button" class="revoke-btn" :disabled="pending" @click="change(item.id)">撤销</button>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.share {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
  overflow-wrap: anywhere;
}

.empty-callout {
  padding: 14px;
  border-radius: var(--radius-md);
  background: var(--surface-secondary);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.empty-callout p {
  font-size: 12.5px;
  color: var(--muted);
  line-height: 1.5;
}

.create-box,
.created-box {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.target-pill {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 8px 11px;
  border-radius: 10px;
  background: var(--surface-secondary);
  font-size: 12.5px;
  min-width: 0;
}

.target-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--fg);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.target-sep,
.target-screen {
  color: var(--muted);
  font-size: 12px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.field-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}

.select-field {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
}

.field-label {
  font-size: 11.5px;
  font-weight: 500;
  color: var(--muted);
  padding-left: 2px;
}

.select-wrap {
  position: relative;
  display: flex;
  align-items: center;
}

.select-wrap select {
  width: 100%;
  height: 38px;
  padding: 0 30px 0 11px;
  border-radius: 10px;
  background: var(--input-bg);
  border: 1px solid var(--separator);
  color: var(--fg);
  font-size: 14px;
  font-weight: 500;
  appearance: none;
  -webkit-appearance: none;
  cursor: pointer;
  transition: border-color 0.15s var(--ease-apple), background-color 0.15s var(--ease-apple);
}

.select-wrap select:focus {
  border-color: var(--accent);
  background: var(--input-focus-bg);
  box-shadow: 0 0 0 3px var(--accent-ring);
  outline: none;
}

.select-chevron {
  position: absolute;
  right: 10px;
  color: var(--muted);
  pointer-events: none;
}

.notice-box {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 10px 11px;
  border-radius: 11px;
  background: var(--surface-secondary);
  color: var(--muted);
  font-size: 12px;
  line-height: 1.5;
}

.notice-box svg {
  flex-shrink: 0;
  margin-top: 1px;
}

.notice-box.danger {
  background: var(--danger-dim);
  color: var(--danger-text);
}

.notice-sub {
  margin-top: 3px;
  font-size: 11.5px;
  opacity: 0.85;
}

.full-btn {
  width: 100%;
  height: 38px;
  font-size: 13.5px;
}

/* 已生成链接态 */
.created-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.perm-badge {
  font-size: 11px;
  font-weight: 600;
  padding: 3px 9px;
  border-radius: 999px;
  white-space: nowrap;
}

.perm-badge.is-control {
  background: var(--danger-dim);
  color: var(--danger-text);
}

.perm-badge.is-view {
  background: var(--accent-dim);
  color: var(--accent-text);
}

.qr-card {
  align-self: center;
  width: 148px;
  height: 148px;
  padding: 8px;
  border-radius: 14px;
  background: #ffffff;
  box-shadow: var(--shadow-card);
  border: 1px solid var(--separator);
  display: grid;
  place-items: center;
}

.qr-card img {
  width: 100%;
  height: 100%;
  display: block;
}

.url-input {
  height: 36px;
  font-size: 12px;
  padding: 0 10px;
}

.hint-line {
  font-size: 11.5px;
  color: var(--muted);
  line-height: 1.45;
}

.btn-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.grow-btn {
  flex: 1;
}

.err-box {
  font-size: 12px;
  font-weight: 500;
  color: var(--danger-text);
  background: var(--danger-dim);
  padding: 8px 10px;
  border-radius: 10px;
}

/* 有效分享列表 */
.active-shares {
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding-top: 8px;
  border-top: 1px solid var(--separator);
}

.section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12px;
  font-weight: 600;
  color: var(--muted);
}

.count-pill {
  font-size: 11px;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--surface-secondary);
  color: var(--fg);
}

.share-list {
  display: flex;
  flex-direction: column;
  background: var(--surface-secondary);
  border-radius: 12px;
  overflow: hidden;
}

.share-row {
  position: relative;
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 10px 11px;
}

.share-row + .share-row::before {
  content: '';
  position: absolute;
  top: 0;
  left: 26px;
  right: 11px;
  height: 1px;
  background: var(--separator);
}

.share-info {
  flex: 1;
  min-width: 0;
}

.share-name {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--fg);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.share-meta {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
  font-size: 11px;
  color: var(--muted);
  margin-top: 2px;
}

.share-meta .live {
  color: var(--ok-text);
  font-weight: 600;
}

.revoke-btn {
  height: 30px;
  padding: 0 11px;
  border-radius: 999px;
  background: var(--danger-dim);
  color: var(--danger-text);
  font-size: 12px;
  font-weight: 600;
  flex-shrink: 0;
  transition: background-color 0.14s var(--ease-apple), color 0.14s var(--ease-apple);
}

.revoke-btn:hover:not(:disabled) {
  background: var(--danger);
  color: #ffffff;
}
</style>
