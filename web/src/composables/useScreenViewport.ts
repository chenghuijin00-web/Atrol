import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch, type Ref } from 'vue'

export interface ScreenViewportOptions {
  /** 全屏容器元素（包含画布与全屏悬浮控制条） */
  containerRef: Ref<HTMLElement | null>
  /** 可滚动的画面视口元素 */
  viewportRef: Ref<HTMLElement | null>
  /** 远程画面 img 元素（用于精确锚点与自然宽高比计算） */
  imgRef: Ref<HTMLImageElement | HTMLCanvasElement | null>
  /** 放大倍数上限，默认 3 */
  maxZoom?: number
  /** 滚轮是否只在 1x 下转发给远程电脑，默认 true */
  zoomSteps?: number[]
}

/**
 * 统一管理实时远程画面的全屏播放与移动端双指缩放/拖放：
 * 1. 全屏：优先使用原生 Fullscreen API，在 iOS Safari 等不支持的环境中自动无缝退化为全视口固定层。
 * 2. 移动端双指缩放与拖放：通过非被动 touchstart/touchmove 与 Safari gesture* 事件拦截，
 *    将双指缩放与双指拖放完全隔离在画面视口内部，不触发浏览器整页缩放、不改变网页布局、不误发远程点击。
 */
export function useScreenViewport(options: ScreenViewportOptions) {
  const maxZoom = options.maxZoom ?? 3
  const zoomSteps = options.zoomSteps ?? [1, 2, 3]

  const zoom = ref(1)
  const isFullscreen = ref(false)
  // 竖屏锁定或不支持方向锁的内置浏览器也能横向显示，物理横屏时不再旋转。
  const portraitPhone = window.matchMedia('(orientation: portrait) and (pointer: coarse), (orientation: portrait) and (max-width: 600px)')
  const portrait = ref(portraitPhone.matches)
  const rotated = computed(() => isFullscreen.value && portrait.value)
  function syncOrientation() {
    portrait.value = portraitPhone.matches
  }

  // 将顺时针旋转后的屏幕坐标还原成画面内的坐标。
  function localPoint(rect: DOMRect, x: number, y: number) {
    return rotated.value
      ? { x: y - rect.top, y: rect.right - x }
      : { x: x - rect.left, y: y - rect.top }
  }

  function imagePoint(rect: DOMRect, clientX: number, clientY: number) {
    const point = localPoint(rect, clientX, clientY)
    return {
      x: point.x / (rotated.value ? rect.height : rect.width),
      y: point.y / (rotated.value ? rect.width : rect.height),
    }
  }

  const isPinching = ref(false)
  const lockedHeight = ref<number | null>(null)
  const imgAspectRatio = ref(16 / 9)

  // 防误触：双指缩放、拖放或长按后短暂屏蔽浏览器合成的 click 事件
  let touchOrigin: { x: number; y: number; time: number } | null = null
  let ignoreClicksUntil = 0
  let wasMultiTouch = false
  let pinchSeq = 0
  let lastWindowWidth = typeof window !== 'undefined' ? window.innerWidth : 0
  let prevBodyOverflow = ''
  let prevHtmlOverflow = ''

  interface PinchState {
    startDist: number
    startZoom: number
    anchorX: number
    anchorY: number
  }
  let pinchState: PinchState | null = null

  const zoomLabel = computed(() => {
    if (zoom.value <= 1.01) return '放大'
    const rounded = Math.round(zoom.value * 10) / 10
    return (Number.isInteger(rounded) ? rounded.toFixed(0) : rounded.toFixed(1)) + '×'
  })

  const zoomBadgeText = computed(() => {
    const rounded = Math.round(zoom.value * 10) / 10
    return (Number.isInteger(rounded) ? rounded.toFixed(0) : rounded.toFixed(1)) + '×'
  })

  const viewportStyle = computed(() => {
    if (isFullscreen.value || zoom.value <= 1 || lockedHeight.value == null) return undefined
    return { height: `${lockedHeight.value}px` }
  })

  const frameBoxStyle = computed(() => {
    if (zoom.value > 1) {
      return { width: `${zoom.value * 100}%` }
    }
    if (isFullscreen.value) {
      // 全屏 1x 下按原始宽高比贴满视口，同时保证 img 的 boundingBox 严格等于画面区域，点击坐标 100% 精确
      const ar = imgAspectRatio.value > 0 ? imgAspectRatio.value : 16 / 9
      return {
        width: `min(100%, calc(var(--plane-height) * ${ar.toFixed(6)}))`,
        aspectRatio: `${ar.toFixed(6)}`,
      }
    }
    return undefined
  })

  function lockInlineHeight() {
    if (isFullscreen.value || lockedHeight.value != null) return
    const el = options.viewportRef.value
    if (!el) return
    const rect = el.getBoundingClientRect()
    if (rect.height >= 120) {
      lockedHeight.value = Math.round(rect.height)
    }
  }

  function unlockInlineHeight() {
    lockedHeight.value = null
  }

  function updateAspectRatio(width?: number, height?: number) {
    if (width && height && width > 0 && height > 0) {
      imgAspectRatio.value = width / height
      return
    }
    const img = options.imgRef.value
    if (img instanceof HTMLImageElement && img.naturalWidth > 0 && img.naturalHeight > 0) {
      imgAspectRatio.value = img.naturalWidth / img.naturalHeight
    }
  }

  function lockPageScroll(lock: boolean) {
    if (typeof document === 'undefined') return
    if (lock) {
      prevBodyOverflow = document.body.style.overflow
      prevHtmlOverflow = document.documentElement.style.overflow
      document.body.style.overflow = 'hidden'
      document.documentElement.style.overflow = 'hidden'
    } else {
      document.body.style.overflow = prevBodyOverflow
      document.documentElement.style.overflow = prevHtmlOverflow
    }
  }

  function getFullscreenElement(): Element | null {
    const doc = document as Document & { webkitFullscreenElement?: Element | null }
    return doc.fullscreenElement || doc.webkitFullscreenElement || null
  }

  async function enterFullscreen() {
    if (isFullscreen.value) return
    updateAspectRatio()
    resetZoom()
    syncOrientation()
    isFullscreen.value = true
    lockPageScroll(true)
    await nextTick()
    const target = options.containerRef.value as (HTMLElement & {
      webkitRequestFullscreen?: () => Promise<void> | void
    }) | null
    if (target) {
      try {
        if (target.requestFullscreen) {
          await target.requestFullscreen()
        } else if (target.webkitRequestFullscreen) {
          await target.webkitRequestFullscreen()
        }
      } catch {
        // iOS Safari 或非用户手势环境下静默保留 CSS 全视口覆盖层
      }
    }
  }

  async function exitFullscreen() {
    if (!isFullscreen.value && !getFullscreenElement()) return
    const active = getFullscreenElement()
    const doc = document as Document & { webkitExitFullscreen?: () => Promise<void> | void }
    if (active) {
      try {
        if (doc.exitFullscreen) await doc.exitFullscreen()
        else if (doc.webkitExitFullscreen) await doc.webkitExitFullscreen()
      } catch {
        // 忽略退出异常
      }
    }
    isFullscreen.value = false
    lockPageScroll(false)
    if (zoom.value > 1) {
      // 退出全屏回到内联视口时还原到 1x，避免内联容器高度突变
      resetZoom()
    } else {
      unlockInlineHeight()
    }
  }

  async function toggleFullscreen() {
    if (isFullscreen.value) await exitFullscreen()
    else await enterFullscreen()
  }

  function onNativeFullscreenChange() {
    // 浏览器通过系统手势或 Esc 退出原生全屏时同步状态
    if (!getFullscreenElement() && isFullscreen.value) {
      // 仅当之前真的进入过原生全屏（或用户在桌面端按 Esc）时同步关闭；
      // 借助 hadNativeFullscreen 标记避免 iOS Safari 无原生全屏时的误判
      if (hadNativeFullscreen) {
        hadNativeFullscreen = false
        isFullscreen.value = false
        lockPageScroll(false)
        if (zoom.value > 1) resetZoom()
        else unlockInlineHeight()
      }
    } else if (getFullscreenElement()) {
      hadNativeFullscreen = true
    }
  }
  let hadNativeFullscreen = false

  function onGlobalKeyDown(ev: KeyboardEvent) {
    if (ev.key === 'Escape' && isFullscreen.value && !getFullscreenElement()) {
      const activeTag = (document.activeElement as HTMLElement | null)?.tagName
      if (activeTag === 'INPUT' || activeTag === 'TEXTAREA') return
      ev.preventDefault()
      void exitFullscreen()
    }
  }

  function onWindowResize() {
    syncOrientation()
    const w = window.innerWidth
    if (Math.abs(w - lastWindowWidth) > 40) {
      lastWindowWidth = w
      if (!isFullscreen.value && zoom.value > 1) {
        resetZoom()
      }
    }
  }

  async function setZoomCentered(targetZoom: number) {
    const el = options.viewportRef.value
    const next = Math.max(1, Math.min(maxZoom, targetZoom))
    if (!el) {
      zoom.value = next
      if (next <= 1) unlockInlineHeight()
      return
    }
    const prevZoom = zoom.value
    const x = el.scrollWidth > 0 ? (el.scrollLeft + el.clientWidth / 2) / el.scrollWidth : 0.5
    const y = el.scrollHeight > 0 ? (el.scrollTop + el.clientHeight / 2) / el.scrollHeight : 0.5
    if (prevZoom <= 1 && next > 1) lockInlineHeight()
    zoom.value = next
    if (next <= 1) unlockInlineHeight()
    await nextTick()
    if (next <= 1) {
      el.scrollLeft = 0
      el.scrollTop = 0
    } else {
      el.scrollLeft = Math.max(0, el.scrollWidth * x - el.clientWidth / 2)
      el.scrollTop = Math.max(0, el.scrollHeight * y - el.clientHeight / 2)
    }
  }

  async function cycleZoom() {
    // 兼容连续双指缩放后的步进切换：找下一个比当前值大的档位，否则归 1
    const nextStep = zoomSteps.find((step) => step > zoom.value + 0.15) ?? zoomSteps[0]
    await setZoomCentered(nextStep)
  }

  function resetZoom() {
    zoom.value = 1
    unlockInlineHeight()
    const el = options.viewportRef.value
    if (el) {
      el.scrollLeft = 0
      el.scrollTop = 0
    }
  }

  function cancelContact() {
    touchOrigin = null
    ignoreClicksUntil = performance.now() + 600
  }

  function computePinchAnchor(midX: number, midY: number): { anchorX: number; anchorY: number } {
    const el = options.viewportRef.value
    const img = options.imgRef.value
    if (!el) return { anchorX: 0.5, anchorY: 0.5 }
    if (zoom.value <= 1 && img) {
      const imgRect = img.getBoundingClientRect()
      if (imgRect.width > 0 && imgRect.height > 0) {
        const point = imagePoint(imgRect, midX, midY)
        return {
          anchorX: Math.max(0, Math.min(1, point.x)),
          anchorY: Math.max(0, Math.min(1, point.y)),
        }
      }
    }
    const rect = el.getBoundingClientRect()
    const point = localPoint(rect, midX, midY)
    const sw = Math.max(1, el.scrollWidth)
    const sh = Math.max(1, el.scrollHeight)
    return {
      anchorX: Math.max(0, Math.min(1, (el.scrollLeft + point.x) / sw)),
      anchorY: Math.max(0, Math.min(1, (el.scrollTop + point.y) / sh)),
    }
  }

  function beginPinch(touches: TouchList) {
    const t0 = touches[0]
    const t1 = touches[1]
    const dist = Math.max(12, Math.hypot(t1.clientX - t0.clientX, t1.clientY - t0.clientY))
    const midX = (t0.clientX + t1.clientX) / 2
    const midY = (t0.clientY + t1.clientY) / 2
    const { anchorX, anchorY } = computePinchAnchor(midX, midY)
    pinchState = {
      startDist: dist,
      startZoom: zoom.value,
      anchorX,
      anchorY,
    }
    isPinching.value = true
    wasMultiTouch = true
    cancelContact()
  }

  function onTouchStart(ev: TouchEvent) {
    if (ev.touches.length >= 2) {
      // 双指落屏即阻止浏览器默认缩放，确保网页布局不动
      if (ev.cancelable) ev.preventDefault()
      beginPinch(ev.touches)
      return
    }
    if (wasMultiTouch) {
      cancelContact()
      return
    }
    if (ev.touches.length === 1) {
      const touch = ev.touches[0]
      touchOrigin = { x: touch.clientX, y: touch.clientY, time: performance.now() }
      ignoreClicksUntil = 0
    }
  }

  function onTouchMove(ev: TouchEvent) {
    if (ev.touches.length >= 2) {
      if (ev.cancelable) ev.preventDefault()
      if (!pinchState) {
        beginPinch(ev.touches)
        return
      }
      const t0 = ev.touches[0]
      const t1 = ev.touches[1]
      const curDist = Math.max(12, Math.hypot(t1.clientX - t0.clientX, t1.clientY - t0.clientY))
      const curMidX = (t0.clientX + t1.clientX) / 2
      const curMidY = (t0.clientY + t1.clientY) / 2
      const rawZoom = pinchState.startZoom * (curDist / pinchState.startDist)
      const nextZoom = Math.max(1, Math.min(maxZoom, Math.round(rawZoom * 100) / 100))

      if (zoom.value <= 1 && nextZoom > 1) {
        lockInlineHeight()
      }
      zoom.value = nextZoom
      if (nextZoom <= 1) {
        unlockInlineHeight()
      }

      const seq = ++pinchSeq
      const { anchorX, anchorY } = pinchState
      void nextTick(() => {
        if (seq !== pinchSeq) return
        const el = options.viewportRef.value
        if (!el) return
        if (zoom.value <= 1) {
          el.scrollLeft = 0
          el.scrollTop = 0
          return
        }
        const rect = el.getBoundingClientRect()
        const point = localPoint(rect, curMidX, curMidY)
        const targetLeft = el.scrollWidth * anchorX - point.x
        const targetTop = el.scrollHeight * anchorY - point.y
        el.scrollLeft = Math.max(0, Math.min(el.scrollWidth - el.clientWidth, targetLeft))
        el.scrollTop = Math.max(0, Math.min(el.scrollHeight - el.clientHeight, targetTop))
      })
      cancelContact()
      return
    }

    // 单指滑动超过 8px 视为拖放滚动，屏蔽后续点击
    if (!touchOrigin || ev.touches.length !== 1 || wasMultiTouch) {
      cancelContact()
      return
    }
    const touch = ev.touches[0]
    if (Math.hypot(touch.clientX - touchOrigin.x, touch.clientY - touchOrigin.y) > 8) {
      cancelContact()
    }
  }

  function onTouchEnd(ev: TouchEvent) {
    if (ev.touches.length < 2 && pinchState) {
      pinchState = null
      isPinching.value = false
      // 接近 1x 时自动吸附回完整适应画面，避免残留 1.02x 的微距滚动条
      if (zoom.value < 1.06) {
        resetZoom()
      }
      cancelContact()
    }
    if (ev.touches.length === 0) {
      if (wasMultiTouch) {
        wasMultiTouch = false
        cancelContact()
        return
      }
      const touch = ev.changedTouches[0]
      if (
        !touchOrigin ||
        !touch ||
        performance.now() - touchOrigin.time > 500 ||
        Math.hypot(touch.clientX - touchOrigin.x, touch.clientY - touchOrigin.y) > 8
      ) {
        cancelContact()
      }
      touchOrigin = null
    }
  }

  function onTouchCancel() {
    pinchState = null
    isPinching.value = false
    wasMultiTouch = false
    cancelContact()
  }

  function onGestureEvent(ev: Event) {
    if (ev.cancelable) ev.preventDefault()
    cancelContact()
  }

  function shouldIgnoreClick(ev?: MouseEvent): boolean {
    if (performance.now() < ignoreClicksUntil) return true
    if (ev && ev.type === 'contextmenu' && touchOrigin) return true
    return false
  }

  // 非被动事件绑定，确保 iOS Safari / Android Chrome / 微信内置浏览器都能拦截双指整页缩放
  let boundEl: HTMLElement | null = null
  function attachListeners(el: HTMLElement | null) {
    if (boundEl === el) return
    detachListeners()
    if (!el) return
    boundEl = el
    el.addEventListener('touchstart', onTouchStart, { passive: false })
    el.addEventListener('touchmove', onTouchMove, { passive: false })
    el.addEventListener('touchend', onTouchEnd, { passive: true })
    el.addEventListener('touchcancel', onTouchCancel, { passive: true })
    el.addEventListener('gesturestart', onGestureEvent, { passive: false })
    el.addEventListener('gesturechange', onGestureEvent, { passive: false })
    el.addEventListener('gestureend', onGestureEvent, { passive: false })
  }

  function detachListeners() {
    if (!boundEl) return
    boundEl.removeEventListener('touchstart', onTouchStart)
    boundEl.removeEventListener('touchmove', onTouchMove)
    boundEl.removeEventListener('touchend', onTouchEnd)
    boundEl.removeEventListener('touchcancel', onTouchCancel)
    boundEl.removeEventListener('gesturestart', onGestureEvent)
    boundEl.removeEventListener('gesturechange', onGestureEvent)
    boundEl.removeEventListener('gestureend', onGestureEvent)
    boundEl = null
  }

  watch(
    options.viewportRef,
    (el) => {
      attachListeners(el)
    },
    { flush: 'post' }
  )

  onMounted(() => {
    attachListeners(options.viewportRef.value)
    document.addEventListener('fullscreenchange', onNativeFullscreenChange)
    document.addEventListener('webkitfullscreenchange', onNativeFullscreenChange)
    window.addEventListener('keydown', onGlobalKeyDown)
    portraitPhone.addEventListener('change', syncOrientation)
    window.addEventListener('resize', onWindowResize)
  })

  onBeforeUnmount(() => {
    detachListeners()
    document.removeEventListener('fullscreenchange', onNativeFullscreenChange)
    document.removeEventListener('webkitfullscreenchange', onNativeFullscreenChange)
    window.removeEventListener('keydown', onGlobalKeyDown)
    portraitPhone.removeEventListener('change', syncOrientation)
    window.removeEventListener('resize', onWindowResize)
    if (isFullscreen.value) {
      lockPageScroll(false)
    }
  })

  return {
    zoom,
    zoomLabel,
    zoomBadgeText,
    isFullscreen,
    rotated,
    imagePoint,
    isPinching,
    viewportStyle,
    frameBoxStyle,
    attachListeners,
    updateAspectRatio,
    enterFullscreen,
    exitFullscreen,
    toggleFullscreen,
    cycleZoom,
    resetZoom,
    setZoomCentered,
    shouldIgnoreClick,
  }
}
