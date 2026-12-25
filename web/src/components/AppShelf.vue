<template>
  <section class="shelf" aria-label="电脑应用">
    <div class="rail" ref="rail">
      <button class="all" :aria-expanded="expanded" @click="expanded = !expanded; editing = false">
        <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true">
          <rect v-for="n in 4" :key="n" :x="n % 2 ? 1 : 9" :y="n > 2 ? 9 : 1" width="5.5" height="5.5" rx="1.4" />
        </svg>{{ expanded ? '收起' : '应用' }}
      </button>
      <button class="write" @click="$emit('write')">发指令</button>
      <span v-if="!expanded && sorted.length" class="rail-sep" aria-hidden="true"></span>
      <template v-if="!expanded">
        <button v-for="app in sorted" :key="app.id" :disabled="busy" :class="{ closing: closable(app) }" @click="launch(app)">
          <i :class="{ running: app.running }" aria-hidden="true"></i>{{ app.name }}<span v-if="closable(app)">× 关闭</span>
        </button>
      </template>
      <span v-else class="hint">{{ device.name }}</span>
    </div>
    <div v-if="expanded" class="drawer">
      <div class="tools">
        <span>{{ editing ? '点星标置顶，用箭头调整顺序' : '再次点击标有「× 关闭」的应用可关窗' }}</span>
        <button @click="editing = !editing">{{ editing ? '完成' : '调整顺序' }}</button>
      </div>
      <div class="mode">
        <button :aria-pressed="!manual" @click="setMode(false)">最近优先</button>
        <button :aria-pressed="manual" @click="setMode(true)">手动排序</button>
      </div>
      <input v-if="!editing" v-model="query" type="search" class="field-input" aria-label="搜索应用" placeholder="搜索此电脑上的应用" />
      <div class="grid" :class="{ arranging: editing }">
        <div v-for="(app, index) in filtered" :key="app.id" class="item">
          <button :disabled="!editing && busy"
            :class="{ pinned: pins.includes(app.id), closing: !editing && closable(app) }"
            :aria-pressed="editing ? pins.includes(app.id) : undefined"
            @click="editing ? pin(app.id) : launch(app)">
            <i :class="{ running: app.running }"></i>{{ app.name }}
            <span v-if="editing" class="star-icon" aria-hidden="true">
              <svg width="13" height="13" viewBox="0 0 24 24" :fill="pins.includes(app.id) ? 'currentColor' : 'none'" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                <polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2" />
              </svg>
            </span>
            <span v-else-if="closable(app)" class="close-tag">× 关闭</span>
          </button>
          <template v-if="editing">
            <button class="order-btn" :aria-label="'上移 ' + app.name" :disabled="index === 0" @click="move(index, -1)">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M18 15l-6-6-6 6" />
              </svg>
            </button>
            <button class="order-btn" :aria-label="'下移 ' + app.name" :disabled="index === sorted.length - 1" @click="move(index, 1)">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M6 9l6 6 6-6" />
              </svg>
            </button>
          </template>
        </div>
      </div>
      <p v-if="!device.apps?.length">等待电脑上报应用。旧版电脑端请更新后重启。</p>
      <p v-else-if="!filtered.length">没有匹配的应用</p>
      <p v-if="busy">任务结束或电脑解锁后可切换应用</p>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, nextTick, watch } from 'vue'
import type { DeviceDTO, QuickApp } from '../api/client'
const props = defineProps<{ device: DeviceDTO }>()
const emit = defineEmits<{ open: [id: string, windowToken?: string]; write: []; toast: [message: string] }>()
const storage = 'ffr.apps.' + props.device.user_id + '.' + props.device.id
const pins = ref<string[]>([])
try {
  const saved = JSON.parse(localStorage.getItem(storage) || '[]')
  if (Array.isArray(saved)) pins.value = saved.filter(id => typeof id === 'string')
} catch { /* 使用初始顺序 */ }
const expanded = ref(false)
const editing = ref(false)
const query = ref('')
const busy = computed(() => props.device.status !== 'online')
const rail = ref<HTMLElement | null>(null)
const manual = ref(localStorage.getItem(storage + '.mode') === 'manual')
function readList(key: string): string[] {
  try {
    const saved = JSON.parse(localStorage.getItem(storage + key) || '[]')
    return Array.isArray(saved) ? saved.filter(id => typeof id === 'string') : []
  } catch { return [] }
}
const recent = ref(readList('.recent'))
const order = ref(readList('.order'))
const sorted = computed(() => {
  const apps = props.device.apps || []
  const priority = manual.value ? order.value : [...pins.value, ...recent.value]
  const ids = [...new Set([...priority, ...apps.map(a => a.id)])]
  return [...apps].sort((a, b) => ids.indexOf(a.id) - ids.indexOf(b.id))
})
const filtered = computed(() => editing.value ? sorted.value : sorted.value.filter(a =>
  (a.name + ' ' + a.id).toLowerCase().includes(query.value.trim().toLowerCase())))
function setMode(value: boolean) {
  if (value && !order.value.length) saveOrder(sorted.value)
  manual.value = value
  localStorage.setItem(storage + '.mode', value ? 'manual' : 'recent')
}
function saveOrder(list: QuickApp[]) {
  order.value = list.map(a => a.id)
  localStorage.setItem(storage + '.order', JSON.stringify(order.value))
}
function move(index: number, by: number) {
  const list = [...sorted.value]
  list.splice(index + by, 0, ...list.splice(index, 1))
  saveOrder(list)
  setMode(true)
}
function pin(id: string) {
  pins.value = pins.value.includes(id) ? pins.value.filter(p => p !== id) : [...pins.value, id]
  localStorage.setItem(storage, JSON.stringify(pins.value))
  setMode(false)
}
const armed = ref<{ id: string; token: string; until: number } | null>(null)
watch(() => props.device.apps, apps => {
  const state = armed.value
  if (!state) return
  const app = apps?.find(a => a.id === state.id)
  if (!app || (state.token && state.token !== app.window)) armed.value = null
  else if (!state.token && app.window && Date.now() < state.until) state.token = app.window
})
function closable(app: QuickApp) {
  return !!app.window && app.id === armed.value?.id && armed.value.token === app.window
}
let lastTap = -Infinity
function launch(app: QuickApp, action: 'toggle' | 'open' | 'close' = 'toggle') {
  if (busy.value || performance.now() - lastTap < 550) return false
  const closing = action === 'close' || (action === 'toggle' && closable(app))
  if (closing && !app.window) {
    emit('toast', '没有可关闭的窗口，请检查电脑端是否已更新')
    return false
  }
  lastTap = performance.now()
  armed.value = closing ? null : { id: app.id, token: app.window || '', until: Date.now() + 15000 }
  emit('open', app.id, closing ? app.window : undefined)
  expanded.value = false
  query.value = ''
  if (!closing) {
    recent.value = [app.id, ...recent.value.filter(id => id !== app.id)].slice(0, 64)
    localStorage.setItem(storage + '.recent', JSON.stringify(recent.value))
    if (!manual.value) void nextTick(() => rail.value?.scrollTo({ left: 0 }))
  }
  return true
}
function command(text: string) {
  const match = text.match(/^(?:请|帮我)?(打开|启动|切换到|关闭|关掉)\s*(.+?)[。！!]?$/)
  if (!match) return
  const target = match[2].trim().toLowerCase()
  const app = props.device.apps?.find(a => a.name.toLowerCase() === target || a.id === target)
  if (!app) return
  return launch(app, ['关闭', '关掉'].includes(match[1]) ? 'close' : 'open')
}
defineExpose({ command })
</script>

<style scoped>
.shelf {
  min-width: 0;
  border-top: 1px solid var(--separator);
  border-bottom: 1px solid var(--separator);
}

.rail,
.tools,
button {
  display: flex;
  align-items: center;
  gap: 6px;
}

.rail {
  overflow-x: auto;
  padding: 8px 14px;
  scrollbar-width: none;
  -webkit-mask-image: linear-gradient(90deg, #000 0%, #000 calc(100% - 20px), transparent 100%);
  mask-image: linear-gradient(90deg, #000 0%, #000 calc(100% - 20px), transparent 100%);
}

.rail-sep {
  width: 1px;
  height: 18px;
  background: var(--separator-strong);
  flex: none;
  margin: 0 2px;
}

button {
  flex: none;
  justify-content: center;
  border-radius: 10px;
  min-height: 36px;
  padding: 0 11px;
  font-size: 12.5px;
  font-weight: 500;
  background: var(--surface-secondary);
  color: var(--fg);
  transition: background-color 0.15s var(--ease-apple), color 0.15s var(--ease-apple);
}

button:hover:not(:disabled) {
  background: var(--surface-tertiary);
}

button:active:not(:disabled) {
  transform: scale(0.97);
}

.all,
.pinned,
.tools button {
  color: var(--accent-text);
  background: var(--accent-dim);
  font-weight: 600;
}

.write {
  color: var(--accent-text);
  font-weight: 600;
}

i {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  border: 1px solid var(--separator-strong);
  flex: none;
}

.running {
  background: var(--ok);
  border-color: var(--ok);
}

.drawer {
  padding: 2px 14px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.tools {
  justify-content: space-between;
}

.tools,
p,
.hint {
  color: var(--muted);
  font-size: 12px;
}

.hint {
  margin-left: auto;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mode {
  display: flex;
  padding: 2.5px;
  gap: 2px;
  background: var(--fill-track);
  border-radius: 999px;
}

.mode button {
  flex: 1;
  min-width: 0;
  min-height: 32px;
  border-radius: 999px;
  background: transparent;
  color: var(--muted);
  font-weight: 500;
}

.mode button[aria-pressed='true'] {
  background: var(--fill-pill);
  color: var(--fg);
  font-weight: 600;
  box-shadow: var(--shadow-seg);
}

.grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(136px, 1fr));
  gap: 6px;
  max-height: 32dvh;
  overflow-y: auto;
}

.item {
  display: flex;
  gap: 6px;
}

.item button:first-child {
  flex: 1;
  min-width: 0;
}

.grid.arranging {
  grid-template-columns: 1fr;
}

.order-btn {
  width: 38px;
  padding: 0;
}

.closing {
  color: var(--danger-text);
  background: var(--danger-dim);
  font-weight: 600;
}

.close-tag,
.star-icon {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
}

.grid button {
  justify-content: flex-start;
  overflow-wrap: anywhere;
}

.grid span {
  margin-left: auto;
}

input {
  width: 100%;
  font-size: 16px;
}

@media (max-width: 860px) {
  .rail {
    padding: 8px 10px;
  }

  .drawer {
    padding: 2px 10px 12px;
  }

  button {
    min-height: 40px;
  }
}
</style>
