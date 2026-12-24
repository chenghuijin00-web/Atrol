<template>
  <div class="auth-wrap">
    <!-- 右上角轻量外观切换（浅色 / 深色） -->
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

    <main class="auth-card panel-surface">
      <div class="auth-brand">
        <div class="brand-lockup">
          <svg class="brand-glyph" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <rect x="2.5" y="3.5" width="19" height="13.5" rx="2.5" />
            <path d="M8.5 20.5h7M12 17v3.5" />
          </svg>
          <h1>Freefall Remote</h1>
        </div>
        <p>{{ mode === 'register' ? '首次使用，创建你的个人控屏账号' : '登录以管理同账号下的在线电脑' }}</p>
      </div>

      <form class="auth-form" @submit.prevent="submit">
        <label class="auth-label">
          <span>用户名</span>
          <input
            v-model="username"
            class="field-input auth-input"
            autocomplete="username"
            placeholder="例如 jch"
            required
          />
        </label>

        <label class="auth-label">
          <span>密码</span>
          <input
            v-model="password"
            class="field-input auth-input"
            type="password"
            :autocomplete="mode === 'register' ? 'new-password' : 'current-password'"
            placeholder="至少 6 位"
            required
          />
        </label>

        <div v-if="errorMsg" class="auth-err" role="alert">{{ errorMsg }}</div>

        <button class="btn-primary auth-submit" type="submit" :disabled="loading">
          {{ loading ? '正在验证…' : mode === 'register' ? '创建账号并继续' : '继续' }}
        </button>
      </form>

      <div v-if="initialized && allowRegister" class="auth-switch">
        <button type="button" @click="mode = mode === 'login' ? 'register' : 'login'">
          {{ mode === 'login' ? '创建新账号' : '已有账号？返回登录' }}
        </button>
      </div>
    </main>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { api, setSavedToken, type UserProfile } from '../api/client'
import { currentTheme, toggleTheme } from '../utils/theme'

const emit = defineEmits<{ (e: 'authed', user: UserProfile): void }>()

const initialized = ref(true)
const allowRegister = ref(true)
const mode = ref<'login' | 'register'>('login')
const username = ref('')
const password = ref('')
const loading = ref(false)
const errorMsg = ref('')

onMounted(async () => {
  try {
    const st = await api.authStatus()
    initialized.value = st.initialized
    allowRegister.value = st.allow_register
    if (!st.initialized) mode.value = 'register'
  } catch {
    // 忽略初始化探测失败，保留默认登录态
  }
})

async function submit() {
  errorMsg.value = ''
  loading.value = true
  try {
    const res =
      mode.value === 'register'
        ? await api.register(username.value.trim(), password.value)
        : await api.login(username.value.trim(), password.value)
    setSavedToken(res.token)
    emit('authed', res.user)
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '操作失败'
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.auth-wrap {
  position: relative;
  min-height: 100dvh;
  display: grid;
  place-items: center;
  padding: 24px 16px;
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

.auth-card {
  width: 100%;
  max-width: 400px;
  padding: 36px 28px 30px;
  border-radius: 24px;
  display: flex;
  flex-direction: column;
  gap: 24px;
}

.auth-brand {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
}

.brand-lockup {
  display: inline-flex;
  align-items: center;
  gap: 10px;
}

.brand-glyph {
  color: var(--accent-text);
  flex-shrink: 0;
}

.auth-brand h1 {
  font-family: var(--font-display);
  font-size: 22px;
  font-weight: 700;
  letter-spacing: -0.025em;
  color: var(--fg);
}

.auth-brand p {
  font-size: 13.5px;
  color: var(--muted);
  line-height: 1.45;
}

.auth-form {
  display: flex;
  flex-direction: column;
  gap: 15px;
}

.auth-label {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 13px;
  font-weight: 500;
  color: var(--muted);
}

.auth-input {
  height: 44px;
  padding: 0 14px;
  border-radius: 12px;
}

.auth-err {
  font-size: 13px;
  font-weight: 500;
  color: var(--danger-text);
  background: var(--danger-dim);
  padding: 10px 12px;
  border-radius: 11px;
  line-height: 1.4;
}

.auth-submit {
  width: 100%;
  height: 44px;
  font-size: 15px;
  margin-top: 4px;
}

.auth-switch {
  text-align: center;
  padding-top: 2px;
}

.auth-switch button {
  font-size: 13.5px;
  font-weight: 500;
  color: var(--accent-text);
  padding: 4px 8px;
  border-radius: 8px;
}

.auth-switch button:hover {
  text-decoration: underline;
  text-underline-offset: 3px;
}
</style>
