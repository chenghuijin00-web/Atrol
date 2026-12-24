<template>
  <div class="pad" role="group" aria-label="鼠标触控板" @contextmenu.prevent>
    <div class="surface" @pointerdown="down" @pointermove="move"
      @pointerup="end" @pointercancel="end" @lostpointercapture="end"
      @wheel.prevent="wheel">
      <div class="hint">
        <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" aria-hidden="true">
          <path d="M4 3l16 9-7 1.5L10 20z" />
        </svg>
        <strong>单指移动 · 轻点左键</strong>
        <span>双指上下滚动 · 双指轻点右键</span>
      </div>
      <i v-for="[id, p] in touches" :key="id" :style="{ left: p.x + 'px', top: p.y + 'px' }" />
    </div>
    <div class="keys">
      <button type="button" @click="emit('press', 'click')">左键</button>
      <button type="button" @click="emit('press', 'double')">双击</button>
      <button type="button" @click="emit('press', 'right_click')">右键</button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { reactive } from 'vue'
import { PadGesture, type Point, type PadAction } from '../utils/touchpad'

const props = defineProps<{ rotated?: boolean }>()
function padPoint(e: PointerEvent) {
  return props.rotated ? { x: e.clientY, y: -e.clientX } : { x: e.clientX, y: e.clientY }
}

const emit = defineEmits<{
  move: [dx: number, dy: number]
  scroll: [dy: number]
  press: [action: PadAction]
}>()
const gesture = new PadGesture()
const touches = reactive(new Map<number, Point>())

function down(e: PointerEvent) {
  if (e.button !== 0) return
  const surface = e.currentTarget as HTMLElement
  surface.setPointerCapture(e.pointerId)
  gesture.down(e.pointerId, padPoint(e), e.timeStamp)
  touches.set(e.pointerId, { x: e.offsetX, y: e.offsetY })
}

function move(e: PointerEvent) {
  if (!touches.has(e.pointerId)) return
  touches.set(e.pointerId, { x: e.offsetX, y: e.offsetY })
  const result = gesture.move(e.pointerId, padPoint(e))
  if (result?.action === 'move') emit('move', result.x, result.y)
  if (result?.action === 'scroll') emit('scroll', result.dy)
}

function end(e: PointerEvent) {
  if (e.type === 'pointerup') move(e)
  touches.delete(e.pointerId)
  const tap = gesture.up(e.pointerId, e.timeStamp, e.type !== 'pointerup')
  if (tap) emit('press', tap)
}

function wheel(e: WheelEvent) {
  if (e.deltaY) emit('scroll', -Math.sign(e.deltaY))
}
</script>

<style scoped>
.pad {
  border-radius: 16px;
  border: 1px solid var(--separator);
  background: var(--surface-secondary);
  overflow: hidden;
  user-select: none;
  -webkit-user-select: none;
  -webkit-touch-callout: none;
}

.surface {
  position: relative;
  display: grid;
  place-items: center;
  height: clamp(128px, 22dvh, 210px);
  touch-action: none;
  cursor: grab;
  overflow: hidden;
  background: radial-gradient(circle, var(--separator-strong) 0.75px, transparent 1px) center / 14px 14px;
}

.surface:active {
  cursor: grabbing;
}

.hint {
  display: grid;
  justify-items: center;
  gap: 5px;
  color: var(--muted);
  font-size: 12px;
  pointer-events: none;
}

.hint strong {
  color: var(--fg);
  font-size: 13.5px;
  font-weight: 600;
}

.surface i {
  position: absolute;
  width: 36px;
  height: 36px;
  transform: translate(-50%, -50%);
  border-radius: 50%;
  border: 1.5px solid var(--accent);
  background: var(--accent-dim);
  pointer-events: none;
}

.keys {
  display: flex;
  border-top: 1px solid var(--separator);
}

.keys button {
  flex: 1;
  height: 42px;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--fg);
  background: var(--surface);
  touch-action: manipulation;
  transition: background-color 0.14s var(--ease-apple), color 0.14s var(--ease-apple);
}

.keys button + button {
  border-left: 1px solid var(--separator);
}

.keys button:hover {
  background: var(--surface-hover);
}

.keys button:active {
  background: var(--accent-dim);
  color: var(--accent-text);
}

.keys button:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: -3px;
}
</style>
