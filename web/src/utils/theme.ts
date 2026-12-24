/**
 * Apple 外观主题管理（浅色 / 深色 / 跟随系统）。
 * 默认跟随系统偏好并在无偏好时优先 Apple 经典浅色，支持一键切换并同步状态栏 theme-color。
 */

import { ref } from 'vue'

export type ThemeMode = 'light' | 'dark'

const THEME_STORAGE_KEY = 'ffr_theme_v1'

function detectInitialTheme(): ThemeMode {
  try {
    const saved = localStorage.getItem(THEME_STORAGE_KEY)
    if (saved === 'light' || saved === 'dark') return saved
  } catch {
    // 忽略隐私模式 storage 异常
  }
  if (typeof window !== 'undefined' && window.matchMedia?.('(prefers-color-scheme: dark)').matches) {
    return 'dark'
  }
  return 'light'
}

export const currentTheme = ref<ThemeMode>(detectInitialTheme())

/**
 * 将主题写入根节点并同步移动端浏览器状态栏颜色。
 */
export function applyTheme(theme: ThemeMode, persist = true): void {
  currentTheme.value = theme
  if (typeof document !== 'undefined') {
    document.documentElement.setAttribute('data-theme', theme)
    const metaTheme = document.querySelector('meta[name="theme-color"]')
    if (metaTheme) {
      metaTheme.setAttribute('content', theme === 'dark' ? '#000000' : '#f5f5f7')
    }
    const metaStatus = document.querySelector('meta[name="apple-mobile-web-app-status-bar-style"]')
    if (metaStatus) {
      metaStatus.setAttribute('content', theme === 'dark' ? 'black-translucent' : 'default')
    }
  }
  if (persist) {
    try {
      localStorage.setItem(THEME_STORAGE_KEY, theme)
    } catch {
      // 忽略写入异常
    }
  }
}

/**
 * 在 Apple 浅色与深色外观之间切换。
 */
export function toggleTheme(): void {
  applyTheme(currentTheme.value === 'dark' ? 'light' : 'dark', true)
}
