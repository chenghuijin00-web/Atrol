<template>
  <section class="panel-surface model-panel">
    <div class="panel-head">
      <div>
        <h2 class="panel-title">模型预设</h2>
        <div class="panel-sub">选模板填 API Key，测通视觉后即可热切换</div>
      </div>
    </div>

    <!-- Apple 过滤胶囊：预设模板快速切换 -->
    <div class="preset-bar">
      <button
        v-for="tpl in presets"
        :key="tpl.code"
        type="button"
        class="preset-chip"
        :class="{ on: form.template_code === tpl.code }"
        @click="applyTemplate(tpl)"
      >
        {{ tpl.title.replace(' 官方', '') }}
      </button>
    </div>

    <!-- 已保存的配置方案（快速切换） -->
    <div v-if="profiles.length > 0" class="saved-strip">
      <button
        v-for="p in profiles"
        :key="p.id"
        type="button"
        class="saved-pill"
        :class="{ on: editingId === p.id }"
        @click="loadProfile(p)"
      >
        <span class="dot" :class="p.last_test_status === 'passed' ? 'online' : p.last_test_status === 'failed' ? 'danger' : 'offline'"></span>
        <span>{{ p.name }}</span>
        <span v-if="p.id === activeDeviceProfileId" class="bound-tag">当前</span>
      </button>
      <button type="button" class="saved-pill add-pill" @click="startNew">+ 新方案</button>
    </div>

    <!-- macOS / iOS 系统设置风格分组表单 -->
    <div class="cfg-group">
      <label class="cfg-row">
        <span class="cfg-label">方案名称</span>
        <input v-model="form.name" class="row-input" placeholder="如 DeepSeek 日常视觉" />
      </label>

      <label class="cfg-row">
        <span class="cfg-label">接口地址</span>
        <input
          v-model="form.base_url"
          class="row-input mono"
          placeholder="https://api.deepseek.com"
          @input="markDirty"
        />
      </label>

      <label class="cfg-row">
        <span class="cfg-label">API Key</span>
        <div class="row-control">
          <input
            v-model="form.api_key"
            class="row-input mono"
            :type="showKey ? 'text' : 'password'"
            autocomplete="new-password"
            :placeholder="currentKeyPlaceholder"
            @input="markDirty"
          />
          <button class="pull-btn" type="button" @click="showKey = !showKey">
            {{ showKey ? '隐藏' : '查看' }}
          </button>
        </div>
      </label>

      <div class="cfg-row model-row-wrap">
        <span class="cfg-label">视觉模型</span>
        <div class="model-col">
          <div class="row-control">
            <input
              v-model="form.model_name"
              class="row-input mono"
              aria-label="视觉模型"
              placeholder="必须支持图像理解，如 deepseek-flash"
              @input="markDirty"
            />
            <button class="pull-btn" type="button" :disabled="fetchingModels" @click="pullRemoteModels">
              {{ fetchingModels ? '…' : '拉取' }}
            </button>
          </div>
          <!-- 跨桌面/移动端都可点选的模型标签 -->
          <div v-if="visibleSuggestions.length > 0" class="suggest-chips">
            <button
              v-for="m in visibleSuggestions"
              :key="m"
              type="button"
              class="suggest-chip mono"
              :class="{ on: form.model_name === m }"
              @click="pickModel(m)"
            >
              {{ m }}
            </button>
          </div>
        </div>
      </div>

      <label class="cfg-row">
        <span class="cfg-label">语音 STT</span>
        <input
          v-model="form.stt_spec"
          class="row-input mono"
          placeholder="选填，如 deepseek:asr / openai:gpt-4o-mini-transcribe"
        />
      </label>
    </div>

    <!-- 状态与动作融合行 -->
    <div class="cfg-footer">
      <div class="verify-status" :class="testStatusClass">
        <svg v-if="testStatusClass === 'ok'" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M20 6L9 17l-5-5" />
        </svg>
        <span>{{ testHint }}</span>
      </div>
      <div class="cfg-btns">
        <button class="btn-outline" type="button" :disabled="testing" @click="runVisionTest">
          {{ testing ? '测试中…' : '测视觉' }}
        </button>
        <button class="btn-primary" type="button" :disabled="saving" @click="saveAndSync">
          {{ saving ? '保存中…' : activeDeviceId ? '保存并同步' : '保存方案' }}
        </button>
      </div>
    </div>

    <!-- iOS 设置页风格隐私脚注 -->
    <div class="vault-note">
      <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
        <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />
      </svg>
      <span>服务端 AES-256 加密托管，设备端仅内存注入</span>
      <template v-if="editingId">
        <div v-if="confirmDelete" class="del-confirm">
          <button class="del-confirm-btn" type="button" @click="removeProfile">确认删除</button>
          <button class="del-cancel-btn" type="button" @click="confirmDelete = false">取消</button>
        </div>
        <button v-else class="del-link" type="button" @click="askDelete">删除方案</button>
      </template>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { api, type ModelPresetTemplate, type ModelProfileDTO } from '../api/client'

const props = defineProps<{
  presets: ModelPresetTemplate[]
  profiles: ModelProfileDTO[]
  activeDeviceId: string
  activeDeviceProfileId: string | null
}>()

const emit = defineEmits<{
  (e: 'refresh'): void
  (e: 'toast', message: string): void
}>()

const editingId = ref<string | null>(null)
const showKey = ref(false)
const remoteModels = ref<string[]>([])
const testing = ref(false)
const saving = ref(false)
const fetchingModels = ref(false)
const confirmDelete = ref(false)
const testStatusClass = ref<'idle' | 'ok' | 'err'>('idle')
const testHint = ref('填好 Key 后点「测视觉」验真图像理解')

let delResetTimer: number | null = null

const form = reactive({
  name: 'DeepSeek 官方',
  template_code: 'deepseek',
  vendor: 'deepseek',
  base_url: 'https://api.deepseek.com',
  model_name: 'deepseek-flash',
  stt_spec: 'deepseek:asr',
  api_key: '',
  is_default: true,
})

const editingProfile = computed(() => props.profiles.find((p) => p.id === editingId.value) || null)

const currentPreset = computed(() => props.presets.find((t) => t.code === form.template_code) || null)

const visibleSuggestions = computed(() => {
  const base = currentPreset.value?.recommended_models || []
  const merged = Array.from(new Set([...remoteModels.value, ...base]))
  const q = form.model_name.trim().toLowerCase()
  if (merged.length <= 1 && merged[0] === form.model_name) return []
  if (remoteModels.value.length > 0 && q) {
    const filtered = merged.filter((m) => m.toLowerCase().includes(q))
    if (filtered.length > 0) return filtered.slice(0, 12)
  }
  return merged.slice(0, 12)
})

const currentKeyPlaceholder = computed(() => {
  if (editingProfile.value?.has_key) {
    return `${editingProfile.value.key_masked}（留空不变）`
  }
  if (currentPreset.value && !currentPreset.value.requires_key) {
    return '本机 Ollama 无需填写 Key'
  }
  return '粘贴 API Key'
})

watch(
  () => [props.profiles, props.activeDeviceProfileId] as const,
  ([list, boundId]) => {
    if (editingId.value && list.some((p) => p.id === editingId.value)) return
    const target = list.find((p) => p.id === boundId) || list[0]
    if (target) {
      loadProfile(target)
    } else if (props.presets.length > 0 && !editingId.value) {
      applyTemplate(props.presets[0])
    }
  },
  { immediate: true }
)

onBeforeUnmount(() => {
  if (delResetTimer) window.clearTimeout(delResetTimer)
})

function markDirty() {
  if (testStatusClass.value !== 'idle') {
    testStatusClass.value = 'idle'
    testHint.value = '参数已修改，建议重新点「测视觉」验真'
  }
}

function pickModel(m: string) {
  form.model_name = m
  markDirty()
}

function applyTemplate(tpl: ModelPresetTemplate) {
  confirmDelete.value = false
  remoteModels.value = []
  const existing = props.profiles.find((p) => p.template_code === tpl.code)
  if (existing) {
    loadProfile(existing)
    return
  }
  editingId.value = null
  form.name = tpl.title
  form.template_code = tpl.code
  form.vendor = tpl.vendor
  form.base_url = tpl.base_url
  form.model_name = tpl.default_model
  form.stt_spec = tpl.default_stt
  form.api_key = ''
  form.is_default = props.profiles.length === 0
  testStatusClass.value = 'idle'
  testHint.value = tpl.requires_key ? '填入 API Key 后点「测视觉」' : '本机免 Key，可直接点「测视觉」'
}

function startNew() {
  confirmDelete.value = false
  remoteModels.value = []
  editingId.value = null
  const relay = props.presets.find((t) => t.code === 'relay') || props.presets[0]
  if (relay) {
    form.name = `${relay.title} #${props.profiles.length + 1}`
    form.template_code = relay.code
    form.vendor = relay.vendor
    form.base_url = relay.base_url
    form.model_name = relay.default_model
    form.stt_spec = relay.default_stt
    form.api_key = ''
  }
  testStatusClass.value = 'idle'
  testHint.value = '新建自定义中转或模型方案'
}

function loadProfile(p: ModelProfileDTO) {
  confirmDelete.value = false
  remoteModels.value = []
  editingId.value = p.id
  form.name = p.name
  form.template_code = p.template_code
  form.vendor = p.vendor
  form.base_url = p.base_url
  form.model_name = p.model_name
  form.stt_spec = p.stt_spec
  form.api_key = ''
  form.is_default = p.is_default
  if (p.last_test_status === 'passed') {
    testStatusClass.value = 'ok'
    testHint.value = p.last_test_message || `视觉已测通 · ${p.last_test_ms ?? 0}ms`
  } else if (p.last_test_status === 'failed') {
    testStatusClass.value = 'err'
    testHint.value = p.last_test_message || '上次测试未通过'
  } else {
    testStatusClass.value = 'idle'
    testHint.value = '可点「测视觉」验证图像理解能力'
  }
}

async function pullRemoteModels() {
  if (!form.base_url.trim()) {
    emit('toast', '请先填写接口地址（Base URL）')
    return
  }
  fetchingModels.value = true
  try {
    const res = await api.fetchRemoteModels({
      profile_id: editingId.value || undefined,
      vendor: form.vendor,
      base_url: form.base_url.trim(),
      api_key: form.api_key.trim() || undefined,
    })
    remoteModels.value = res.models
    emit('toast', res.models.length ? `已拉取 ${res.models.length} 个模型，直接点下方标签选择` : '远端未返回可用模型列表')
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '拉取模型列表失败')
  } finally {
    fetchingModels.value = false
  }
}

async function runVisionTest() {
  if (!form.base_url.trim() || !form.model_name.trim()) {
    emit('toast', '请先填好接口地址和视觉模型名')
    return
  }
  testing.value = true
  testStatusClass.value = 'idle'
  testHint.value = '正在发送 64×64 测试图验证视觉能力…'
  try {
    const res = await api.testModel({
      profile_id: editingId.value || undefined,
      vendor: form.vendor,
      base_url: form.base_url.trim(),
      model_name: form.model_name.trim(),
      api_key: form.api_key.trim() || undefined,
    })
    testStatusClass.value = res.ok ? 'ok' : 'err'
    testHint.value = res.ok ? `视觉已测通 · ${res.latency_ms}ms` : res.message
    emit('toast', res.ok ? `测试通过：${res.reply}` : `测试失败：${res.message}`)
    if (editingId.value) emit('refresh')
  } catch (err) {
    testStatusClass.value = 'err'
    testHint.value = err instanceof Error ? err.message : '测试异常'
  } finally {
    testing.value = false
  }
}

async function saveAndSync() {
  if (!form.base_url.trim()) {
    emit('toast', '请填写接口地址（Base URL）')
    return
  }
  if (!form.model_name.trim()) {
    emit('toast', '请填写视觉模型名')
    return
  }
  const trimmedKey = form.api_key.trim()
  if (trimmedKey && /^https?:\/\//i.test(trimmedKey)) {
    emit('toast', 'API Key 看起来像是一个网址（http://...），请检查是否粘贴错了')
    return
  }
  saving.value = true
  try {
    const payload = {
      name: form.name.trim() || form.model_name.trim(),
      template_code: form.template_code,
      vendor: form.vendor,
      base_url: form.base_url.trim(),
      model_name: form.model_name.trim(),
      stt_spec: form.stt_spec.trim(),
      api_key: trimmedKey || undefined,
      is_default: form.is_default,
    }
    const saved = editingId.value
      ? await api.updateProfile(editingId.value, payload)
      : await api.createProfile(payload)
    editingId.value = saved.id
    form.api_key = ''
    if (props.activeDeviceId) {
      await api.updateDevice(props.activeDeviceId, { active_model_profile_id: saved.id })
      emit('toast', `已保存并同步到当前设备：${saved.model_name}`)
    } else {
      emit('toast', `已加密保存模型方案：${saved.name}`)
    }
    emit('refresh')
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '保存失败')
  } finally {
    saving.value = false
  }
}

function askDelete() {
  confirmDelete.value = true
  if (delResetTimer) window.clearTimeout(delResetTimer)
  delResetTimer = window.setTimeout(() => {
    confirmDelete.value = false
  }, 4500)
}

async function removeProfile() {
  if (!editingId.value) return
  confirmDelete.value = false
  try {
    await api.deleteProfile(editingId.value)
    editingId.value = null
    emit('refresh')
    emit('toast', '模型方案已删除')
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '删除失败')
  }
}
</script>

<style scoped>
.model-panel {
  padding: 18px;
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-width: 0;
  max-width: 100%;
  overflow: hidden;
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

.preset-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.preset-chip {
  font-size: 12.5px;
  font-weight: 500;
  padding: 6px 12px;
  border-radius: 999px;
  background: var(--surface-secondary);
  color: var(--muted);
  transition: background-color 0.16s var(--ease-apple), color 0.16s var(--ease-apple);
}

.preset-chip:hover {
  background: var(--surface-tertiary);
  color: var(--fg);
}

.preset-chip.on {
  background: var(--accent);
  color: #ffffff;
  font-weight: 600;
}

.saved-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.saved-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-weight: 500;
  padding: 5px 11px;
  border-radius: 999px;
  background: var(--surface-secondary);
  color: var(--muted);
  transition: background-color 0.16s var(--ease-apple), color 0.16s var(--ease-apple);
}

.saved-pill:hover {
  color: var(--fg);
}

.saved-pill.on {
  background: var(--accent-dim);
  color: var(--accent-text);
  font-weight: 600;
}

.bound-tag {
  font-size: 11px;
  font-weight: 600;
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--surface);
  color: var(--accent-text);
}

.add-pill {
  color: var(--accent-text);
  background: transparent;
  border: 1px dashed var(--separator-strong);
}

.add-pill:hover {
  background: var(--accent-dim);
  border-color: transparent;
}

/* Apple Inset Grouped 表单 */
.cfg-group {
  display: flex;
  flex-direction: column;
  background: var(--surface-secondary);
  border-radius: var(--radius-lg);
  overflow: hidden;
}

.cfg-row {
  position: relative;
  display: grid;
  grid-template-columns: 74px minmax(0, 1fr);
  align-items: center;
  gap: 10px;
  padding: 9px 13px;
  min-width: 0;
  transition: background-color 0.15s var(--ease-apple);
}

.cfg-row + .cfg-row::before {
  content: '';
  position: absolute;
  top: 0;
  left: 13px;
  right: 13px;
  height: 1px;
  background: var(--separator);
}

.cfg-row:focus-within {
  background: var(--surface-hover);
}

.model-row-wrap {
  align-items: start;
}

.model-row-wrap .cfg-label {
  padding-top: 6px;
}

.cfg-label {
  font-size: 12.5px;
  font-weight: 500;
  color: var(--muted);
}

.row-control {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  width: 100%;
}

.row-input {
  width: 100%;
  min-width: 0;
  height: 32px;
  padding: 0 2px;
  color: var(--fg);
  font-size: 16px;
  background: transparent;
}

.row-input::placeholder {
  color: var(--dim);
  opacity: 1;
}

.row-input:focus {
  outline: none;
}

.model-col {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}

.suggest-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  max-height: 82px;
  overflow-y: auto;
  padding-bottom: 2px;
}

.suggest-chip {
  font-size: 11.5px;
  padding: 4px 9px;
  border-radius: 999px;
  background: var(--surface);
  color: var(--muted);
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  transition: background-color 0.14s var(--ease-apple), color 0.14s var(--ease-apple);
}

.suggest-chip:hover {
  color: var(--fg);
}

.suggest-chip.on {
  background: var(--accent);
  color: #ffffff;
}

.pull-btn {
  height: 28px;
  padding: 0 11px;
  border-radius: 999px;
  background: var(--surface);
  color: var(--accent-text);
  font-size: 12px;
  font-weight: 600;
  flex-shrink: 0;
  white-space: nowrap;
  transition: background-color 0.14s var(--ease-apple), color 0.14s var(--ease-apple);
}

.pull-btn:hover:not(:disabled) {
  background: var(--accent-dim);
}

@media (max-width: 480px) {
  .cfg-row {
    grid-template-columns: 1fr;
    gap: 3px;
    padding: 10px 13px;
  }

  .model-row-wrap .cfg-label {
    padding-top: 0;
  }
}

.cfg-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  min-width: 0;
}

.verify-status {
  display: inline-flex;
  align-items: flex-start;
  gap: 6px;
  font-size: 12px;
  line-height: 1.45;
  font-weight: 500;
  color: var(--muted);
  min-width: 0;
  max-width: 100%;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.verify-status.ok {
  color: var(--ok-text);
}

.verify-status.err {
  color: var(--danger-text);
}

.cfg-btns {
  display: flex;
  gap: 8px;
  flex-shrink: 0;
}

.vault-note {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--dim);
  padding-top: 10px;
  border-top: 1px solid var(--separator);
  flex-wrap: wrap;
}

.del-link {
  margin-left: auto;
  color: var(--danger-text);
  font-size: 12px;
  font-weight: 500;
}

.del-link:hover {
  text-decoration: underline;
  text-underline-offset: 2px;
}

.del-confirm {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.del-confirm-btn {
  font-size: 12px;
  font-weight: 600;
  padding: 4px 10px;
  border-radius: 999px;
  background: var(--danger);
  color: #ffffff;
}

.del-cancel-btn {
  font-size: 12px;
  color: var(--muted);
}
</style>
