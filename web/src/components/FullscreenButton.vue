<template>
  <button type="button" class="fs-trigger" aria-label="全屏播放" title="横屏全屏"
    @click.stop="$emit('open')" @contextmenu.stop.prevent @touchstart.stop @touchend.stop>
    <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor"
      stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
      <path d="M9 4H4v5m11-5h5v5M4 15v5h5m11-5v5h-5" />
    </svg>
  </button>
</template>

<script setup lang="ts">
defineEmits<{ open: [] }>()
</script>

<style scoped>
.fs-trigger {
  position: absolute;
  right: 6px;
  bottom: 6px;
  z-index: 4;
  display: grid;
  place-items: center;
  width: 44px;
  height: 44px;
  padding: 0;
  border: 4px solid transparent;
  border-radius: 15px;
  background: rgba(15, 17, 22, .76) padding-box;
  color: white;
  touch-action: manipulation;
  cursor: pointer;
}
.fs-trigger:active { background-color: #2866d9; }
</style>
