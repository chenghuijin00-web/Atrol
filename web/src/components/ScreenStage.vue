<template>
  <section class="stage-shell panel-surface">
    <button v-if="otherApproval" type="button" class="other-approval" @click="$emit('select-device', otherApproval.id)">
      {{ otherApproval.name }} 正等待审批 · 切换查看
    </button>
    <!-- 顶部 Apple 统一工具条：灵动设备胶囊 + 屏幕切换 + iOS 分段画质控制器 -->
    <div class="stage-top">
      <div class="pill-group">
        <button
          type="button"
          class="dynamic-pill"
          :title="streamTooltip"
          :aria-expanded="switchOpen"
          @click="devices.length > 1 ? switchOpen = !switchOpen : $emit('open-devices')"
        >
          <span class="dot" :class="device?.status || 'offline'"></span>
          <span class="pill-dev-name">{{ device ? device.name : '未选择设备' }}</span>
          <span v-if="device && networkMs != null" class="pill-sep"></span>
          <span v-if="device && networkMs != null" class="mono pill-lat" :class="latencyTone">{{ networkMs }}ms</span>
          <svg v-if="devices.length > 1" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M6 9l6 6 6-6" />
          </svg>
        </button>

        <button
          v-if="device && device.displays.length > 1"
          type="button"
          class="disp-pill"
          title="点击切换主/副屏"
          @click="cycleDisplay"
        >
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <rect x="2.5" y="3.5" width="19" height="13.5" rx="2.5" />
            <path d="M8.5 20.5h7M12 17v3.5" />
          </svg>
          <span>{{ currentDisplayLabel }}</span>
        </button>

        <span
          v-if="device && (device.viewer_count || 0) > 0"
          class="watcher-pill"
          :class="{ control: (device.controller_count || 0) > 0 }"
        >
          <span class="dot" :class="(device.controller_count || 0) > 0 ? 'busy' : 'online'"></span>
          <span>
            {{
              (device.controller_count || 0) <= 0
                ? `${device.viewer_count} 人在看`
                : device.controller_count === device.viewer_count
                  ? `${device.viewer_count} 人在控`
                  : `${device.viewer_count} 人在看 · ${device.controller_count} 可控`
            }}
          </span>
        </span>
      </div>

      <div class="apple-seg" role="group" aria-label="画面清晰度">
        <button
          v-for="q in qualities"
          :key="q.id"
          type="button"
          :class="{ on: quality === q.id, adapted: isAdaptedTo(q.id) }"
          :title="isAdaptedTo(q.id) ? '公网弱网护航中：当前实际以该档位传输，网络稳定后自动恢复' : undefined"
          @click="setQuality(q.id)"
        >
          <span>{{ q.label }}</span>
          <span v-if="isAdaptedTo(q.id)" class="adapt-dot" aria-hidden="true"></span>
        </button>
      </div>
    </div>

    <div v-if="switchOpen" class="switcher" aria-label="切换电脑">
      <div v-if="streamDetailLine" class="switcher-telemetry">
        <span class="dot" :class="streamState?.adapted ? 'busy' : 'online'"></span>
        <span>{{ streamDetailLine }}</span>
      </div>
      <button v-for="item in devices" :key="item.id" :aria-pressed="item.id === device?.id"
        @click="switchOpen = false; $emit('select-device', item.id)">
        <span class="dot" :class="item.status"></span>
        <b>{{ item.name }}</b>
        <span>{{ item.approval ? '待审批' : ({online:'在线',busy:'执行中',offline:'离线',locked:'已锁定',revoked:'已解绑'})[item.status] }}</span>
      </button>
    </div>
    <!-- 主角：Apple Display 风格实时屏幕画布（点击落点 1:1 映射，支持全屏与双指缩放拖放） -->
    <div ref="viewportWrapRef" class="viewport-wrap" :class="{ 'is-fullscreen': isFullscreen }">
      <div class="screen-plane" :class="{ rotated }">
        <!-- 全屏模式悬浮控制胶囊（毛玻璃暗色，可一键收起至边角，不挡 Windows 窗口关闭键） -->
        <div v-if="isFullscreen" class="fs-hud" :class="{ collapsed: fsHudCollapsed }" role="toolbar" aria-label="全屏控制条">
          <template v-if="fsHudCollapsed">
            <button
              type="button"
              class="fs-hud-btn fs-expand-pill"
              aria-label="展开全屏控制条"
              title="展开控制条"
              @click="fsHudCollapsed = false"
            >
              <span class="dot" :class="device?.status || 'offline'"></span>
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M15 18l-6-6 6-6" />
              </svg>
            </button>
          </template>
          <template v-else>
            <button
              type="button"
              class="fs-hud-btn fs-collapse-btn"
              aria-label="收起全屏控制条"
              title="收起至角落（不遮挡窗口按钮）"
              @click="fsHudCollapsed = true"
            >
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M9 18l6-6-6-6" />
              </svg>
            </button>
            <span v-if="device" class="fs-device-tag">
              <span class="dot" :class="device.status || 'offline'"></span>
              <span>{{ device.name }}</span>
              <span v-if="networkMs != null" class="mono fs-lat" :class="latencyTone">{{ networkMs }}ms</span>
            </span>
            <button
              v-if="device && device.displays.length > 1"
              type="button"
              class="fs-hud-btn"
              @click="cycleDisplay"
            >
              {{ currentDisplayLabel }}
            </button>
            <button
              v-if="frameSrc"
              type="button"
              class="fs-hud-btn"
              :title="streamState?.adapted ? '弱网护航中，点击切换清晰度' : '点击切换清晰度'"
              @click="cycleQuality"
            >
              <span>{{ currentQualityLabel }}</span>
              <span v-if="streamState?.adapted" class="adapt-dot" aria-hidden="true"></span>
            </button>
            <button
              v-if="frameSrc"
              type="button"
              class="fs-hud-btn"
              :class="{ on: zoom > 1 }"
              aria-label="全屏切换放大倍数"
              @click="cycleZoom"
            >
              {{ zoomBadgeText }}
            </button>
            <button
              v-if="frameSrc && zoom > 1"
              type="button"
              class="fs-hud-btn"
              @click="resetZoom"
            >
              还原
            </button>
            <button
              v-if="frameSrc && device && device.status !== 'offline'"
              type="button"
              class="fs-hud-btn"
              :class="{ on: padOpen }"
              @click="toggleFsPad"
            >
              触控板
            </button>
            <button
              v-if="frameSrc && device && device.status !== 'offline'"
              type="button"
              class="fs-hud-btn"
              :class="{ on: fsInputOpen }"
              @click="toggleFsInput"
            >
              输字
            </button>
            <button
              type="button"
              class="fs-hud-btn fs-exit"
              aria-label="退出全屏"
              @click="exitFullscreen"
            >
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M8 3v3a2 2 0 0 1-2 2H3M21 8h-3a2 2 0 0 1-2-2V3M3 16h3a2 2 0 0 1 2 2v3M16 21v-3a2 2 0 0 1 2-2h3" />
              </svg>
              <span>退出全屏</span>
            </button>
          </template>
        </div>

        <div
          ref="viewport"
          class="viewport"
          :class="{ magnified: zoom > 1, pinching: isPinching }"
          :style="viewportStyle"
        >
          <div
            v-if="frameSrc"
            class="screen-frame-box"
            :style="frameBoxStyle"
            @contextmenu.prevent="onScreenClick($event, 'right_click')"
            @wheel="onScreenWheel"
          >
            <canvas
              v-if="frameSrc === 'h264'"
              ref="imgRef"
              class="screen-img"
              @click="onScreenClick($event, pointerMode)"
            />
            <img
              v-else
              ref="imgRef"
              :src="frameSrc"
              class="screen-img"
              alt="远程电脑实时画面"
              draggable="false"
              @load="updateAspectRatio(frameMeta?.srcWidth, frameMeta?.srcHeight)"
              @click="onScreenClick($event, pointerMode)"
            />
            <FullscreenButton v-if="!isFullscreen && zoom <= 1" @open="toggleFullscreen" />

            <svg v-if="padOpen" class="pad-pointer" width="21" height="26" viewBox="0 0 21 26"
              :style="{ left: cursor.x * 100 + '%', top: cursor.y * 100 + '%' }" aria-hidden="true">
              <path d="M1 1L19 14H11L15 23L11 25L7 16L1 22Z" fill="#151518" stroke="white" stroke-width="1.7" stroke-linejoin="round" />
            </svg>
            <!-- 点击落点反馈圈（区分左键/双击/右键，精确锚定在画面盒内） -->
            <span
              v-if="ripple"
              :key="ripple.id"
              class="tap-ripple"
              :class="`is-${ripple.action}`"
              :style="{ left: ripple.x + '%', top: ripple.y + '%' }"
            ></span>
          </div>

          <div v-else class="viewport-empty">
            <svg class="empty-glyph" width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <rect x="2.5" y="3.5" width="19" height="13.5" rx="2.5" />
              <path d="M8.5 20.5h7M12 17v3.5" />
            </svg>
            <div class="empty-title">
              {{ !device ? '还没有配对电脑' : device.status === 'offline' ? `${device.name} 当前离线` : previewPaused ? '本机预览已暂停' : '正在连接实时画面…' }}
            </div>
            <div class="empty-sub">
              {{
                !device
                  ? '生成 6 位配对码并在目标电脑运行一条命令，即可绑定并实时控屏。'
                  : device.status === 'offline'
                    ? '在目标电脑运行 start-agent.cmd run 后会自动重连上线。'
                    : previewPaused ? '节省本机内存，不影响手机连接和远程控制。' : '画面接入后可直接触屏点击、滚轮翻页，或用下方语音/文字驱动 Freefall。'
              }}
            </div>
            <div v-if="previewPaused && device && device.status !== 'offline'" class="empty-actions">
              <button type="button" class="btn-primary" @click="$emit('toggle-preview')">开启本机预览</button>
            </div>
            <div v-else-if="!device || device.status === 'offline'" class="empty-actions">
              <button v-if="!device" type="button" class="btn-primary" @click="$emit('request-pair')">配对第一台电脑</button>
              <template v-else>
                <button type="button" class="btn-outline empty-dark-outline" @click="$emit('open-devices')">切换设备</button>
                <button type="button" class="btn-primary" @click="$emit('request-pair')">配对新电脑</button>
              </template>
            </div>
          </div>
        </div>

        <!-- 全屏内嵌悬浮输字与高频快捷键抽屉（不退出全屏即可输字与按 Esc/Enter/右键） -->
        <div v-if="isFullscreen && fsInputOpen && frameSrc && device && device.status !== 'offline'" class="fs-input-drawer">
          <div class="fs-quick-keys">
            <button type="button" class="fs-key-btn" @click="sendKey('esc')">Esc</button>
            <button type="button" class="fs-key-btn" @click="sendKey('enter')">Enter</button>
            <button type="button" class="fs-key-btn" @click="sendKey('backspace')">退格</button>
            <button type="button" class="fs-key-btn" @click="sendKey('alt+tab')">切窗</button>
            <button
              type="button"
              class="fs-key-btn"
              :class="{ on: pointerMode === 'right_click' }"
              @click="togglePointerMode('right_click')"
            >
              {{ pointerMode === 'right_click' ? '右键开' : '右键' }}
            </button>
            <button
              v-for="phrase in [...customPhrases, ...phrases].slice(0, 4)"
              :key="phrase.label"
              type="button"
              class="fs-key-btn phrase"
              @click="insertFsPhrase(phrase.text)"
            >
              {{ phrase.label }}
            </button>
          </div>
          <div class="fs-input-row">
            <input
              ref="fsInputRef"
              v-model="directTextVal"
              maxlength="1000"
              autocomplete="off"
              class="fs-text-input"
              aria-label="全屏向电脑输入文字"
              placeholder="输入文字到当前电脑窗口…"
              @keydown.enter.prevent="!$event.isComposing && submitFsText(true)"
              @keydown.esc.stop.prevent="fsInputOpen = false"
            />
            <button type="button" class="fs-send-sub" :disabled="!directTextVal" @click="submitFsText(false)">仅输入</button>
            <button type="button" class="btn-primary fs-send-main" :disabled="!directTextVal" @click="submitFsText(true)">回车</button>
          </div>
        </div>

        <!-- 全屏内嵌悬浮触控板 -->
        <div v-if="isFullscreen && padOpen && frameSrc && device && device.status !== 'offline'" class="fs-pad-drawer">
          <TouchPad :rotated="rotated" @move="movePad" @press="sendAtPointer" @scroll="sendAtPointer('scroll', $event)" />
        </div>
        <FullscreenButton v-if="frameSrc && !isFullscreen && zoom > 1" @open="toggleFullscreen" />
      </div>
    </div>

    <div v-if="frameMeta && frameSrc && device && device.status !== 'offline'" class="vp-meta">
      <div class="vp-left">
        <button v-if="localPreview" type="button" class="vp-mini-btn" @click="$emit('toggle-preview')">暂停本机预览</button>
        <button type="button" class="pad-toggle" :aria-expanded="padOpen" @click="padOpen = !padOpen">
          <svg width="19" height="16" viewBox="0 0 24 20" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true">
            <rect x="1" y="1" width="22" height="18" rx="4" />
            <path d="M1 13h22M12 13v6" />
          </svg>
          {{ padOpen ? '收起触控板' : '触控板' }}
        </button>
        <button type="button" class="vp-mini-btn" aria-label="切换画面放大倍数" :aria-pressed="zoom > 1" @click="cycleZoom">
          {{ zoomLabel }}
        </button>
      </div>

      <button
        v-if="pointerMode !== 'click'"
        type="button"
        class="vp-mode-pill"
        title="点击取消，恢复左键直控"
        @click="pointerMode = 'click'"
      >
        <span>{{ pointerModeLabel }}</span>
        <span aria-hidden="true">×</span>
      </button>
      <button
        v-else-if="streamState?.adapted"
        type="button"
        class="vp-adapt-pill"
        @click="$emit('toast', `公网拥堵时自动暂用${effectiveQualityLabel}档保流畅，网络稳定 15 秒后恢复`)"
      >
        <span class="adapt-dot" aria-hidden="true"></span>
        <span>暂用{{ effectiveQualityLabel }}</span>
      </button>
      <span v-else class="vp-badge">{{ zoom > 1 ? '拖动画面' : pointerModeLabel }}</span>

      <div class="vp-right">
        <span v-if="padOpen" class="mono vp-res">{{ frameMeta.srcWidth }}×{{ frameMeta.srcHeight }}</span>
        <div v-else class="scroll-pair" role="group" aria-label="快捷滚动">
          <button type="button" class="vp-scroll-btn" aria-label="向上滚动页面" @click="sendQuickScroll(4)">滚↑</button>
          <button type="button" class="vp-scroll-btn" aria-label="向下滚动页面" @click="sendQuickScroll(-4)">滚↓</button>
        </div>
      </div>
    </div>
    <div v-if="padOpen && !isFullscreen && frameSrc && device && device.status !== 'offline'" class="pad-wrap">
      <TouchPad @move="movePad" @press="sendAtPointer" @scroll="sendAtPointer('scroll', $event)" />
    </div>

    <!-- Apple 风格高危审批横幅（仅触发时出现，不遮挡画布） -->
    <div v-if="pendingConfirm" class="approval-bar" role="alert">
      <div class="approval-head">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z" />
          <line x1="12" y1="9" x2="12" y2="13" />
          <line x1="12" y1="17" x2="12.01" y2="17" />
        </svg>
        <span class="approval-title">{{ device?.name }} · {{ pendingConfirm.reason }}</span>
      </div>
      <div class="approval-time">
        {{ remainingApproval ? remainingApproval + ' 秒后自动拒绝' : '审批已到期，请等待电脑反馈' }}
      </div>
      <div class="approval-btns">
        <button type="button" class="btn-outline" :disabled="!remainingApproval || !connected" @click="$emit('confirm-reply', false)">拒绝</button>
        <button type="button" class="btn-amber" :disabled="!remainingApproval || !connected || !frameSrc" @click="$emit('confirm-reply', true)">允许执行</button>
      </div>
    </div>

    <AppShelf ref="shelf" v-if="device && frameSrc" @toast="$emit('toast', $event)" :device="device" @open="(id, token) => $emit('open-app', id, token)" @write="toggleDirectText" />

    <!-- 内联直接输字栏 -->
    <div v-if="directTextOpen" class="direct-bar">
      <div class="direct-target">输入到 {{ device?.name }} · 请先点画面中的目标输入框</div>
      <div class="snippets">
        <button class="kbtn manage" type="button" :aria-expanded="editingPhrases" @click="editingPhrases = !editingPhrases">
          {{ editingPhrases ? '完成' : '常用语' }}
        </button>
        <button v-for="phrase in [...customPhrases, ...phrases]" :key="phrase.label" type="button" class="kbtn"
          @click="insertPhrase(phrase.text)">{{ phrase.label }}</button>
      </div>
      <div v-if="editingPhrases" class="manage-list">
        <div>将下方文字存到此浏览器，仅用于这台电脑。请勿保存密码或密钥。</div>
        <div class="phrase-edit">
          <input class="field-input" maxlength="12" v-model="phraseName" aria-label="常用语名称" placeholder="名称，如「检查日志」" />
          <button class="kbtn" type="button" :disabled="!phraseName.trim() || !directTextVal.trim()" @click="savePhrase">保存</button>
        </div>
        <div v-for="item in customPhrases" :key="item.label" class="phrase-edit">
          <b>{{ item.label }}</b>
          <button type="button" class="kbtn" @click="storePhrases(customPhrases.filter(p => p.label !== item.label))">移除</button>
        </div>
      </div>
      <textarea rows="3" maxlength="1000"
        ref="directInputRef"
        v-model="directTextVal"
        class="field-input direct-input"
        aria-label="直接向电脑输入文字"
        placeholder="输入给电脑上 Agent 的指令，或任意文字"
        @keydown.esc.prevent="directTextOpen = false"
      />
      <div class="direct-actions">
        <span class="counter">{{ directTextVal.length }}/1000</span>
        <button class="btn-outline direct-btn" type="button" @click="submitDirectText(false)">仅输入</button>
        <button class="btn-primary direct-btn" type="button" @click="submitDirectText(true)">输入并回车</button>
        <button class="direct-close" type="button" title="关闭" aria-label="关闭直接输字栏" @click="directTextOpen = false">×</button>
      </div>
    </div>

    <!-- 底部控制台（拇指区） -->
    <div class="control-dock">
      <!-- 单行实时步骤反馈 + 最近任务折叠入口（仅在运行中、有状态反馈或有记录时展示，空闲不占首屏高度） -->
      <div v-if="isRunning || liveTrace || recentTasks.length > 0" class="trace-line" aria-live="polite">
        <div class="trace-left">
          <span class="dot" :class="isRunning ? 'busy' : 'online'"></span>
          <button class="trace-msg" :class="{ expanded: traceExpanded }" :aria-expanded="traceExpanded" @click="traceExpanded = !traceExpanded">{{ liveTrace || '最近任务记录' }}</button>
        </div>
        <div class="trace-right">
          <span v-if="liveStep > 0" class="mono trace-step">步 {{ liveStep }}</span>
          <button
            v-if="recentTasks.length > 0"
            type="button"
            class="history-toggle"
            :class="{ on: historyOpen }"
            @click="historyOpen = !historyOpen"
          >
            记录 {{ recentTasks.length }}
          </button>
        </div>
      </div>

      <!-- 可折叠最近任务记录 -->
      <div v-if="historyOpen && recentTasks.length > 0" class="history-list">
        <div v-for="t in recentTasks.slice(0, 5)" :key="t.id" class="history-item">
          <span class="dot" :class="taskDotClass(t.status)"></span>
          <div class="history-text">
            <div class="history-prompt">{{ t.prompt_text }}</div>
            <div class="history-sub">{{ t.last_message || t.status }} · {{ t.step_count }} 步</div>
          </div>
          <button type="button" class="history-reuse" @click="reusePrompt(t.prompt_text)">复用</button>
        </div>
      </div>

      <!-- Apple 分段演练/实操切换 + 安全审批 + 语音策略 + 融合模型胶囊 -->
      <div class="meta-bar">
        <div class="apple-seg mode-seg" role="group" aria-label="执行模式">
          <button type="button" :class="{ on: runMode === 'dry-run', 'is-dry': runMode === 'dry-run' }" @click="runMode = 'dry-run'">演练</button>
          <button type="button" :class="{ on: runMode === 'live', 'is-live': runMode === 'live' }" @click="runMode = 'live'">实操</button>
        </div>

        <button
          v-if="runMode === 'live'"
          type="button"
          class="meta-chip"
          :class="{ on: confirmations }"
          title="开启后遇到发送、删除等高危操作会先弹窗请你远程确认"
          @click="confirmations = !confirmations"
        >
          {{ confirmations ? '高危审批开' : '免审批' }}
        </button>

        <button type="button" class="meta-chip" :class="{ on: voiceAutoSend }" @click="voiceAutoSend = !voiceAutoSend">
          {{ voiceAutoSend ? '语音直发' : '语音预览' }}
        </button>

        <button type="button" class="model-chip" @click="$emit('open-models')">
          <span class="dot" :class="modelDotClass"></span>
          <span>{{ activeModelName || '未配模型' }}</span>
        </button>
      </div>

      <!-- Apple Magic Keyboard 风格快捷按键排 -->
      <div class="key-rail">
        <button type="button" class="kbtn" @click="sendKey('esc')">Esc</button>
        <button type="button" class="kbtn" @click="sendKey('enter')">Enter</button>
        <button type="button" class="kbtn" @click="sendKey('backspace')">退格</button>
        <button type="button" class="kbtn" @click="sendKey('win')">Win</button>
        <button type="button" class="kbtn" @click="sendKey('alt+tab')">切窗</button>
        <button type="button" class="kbtn" :class="{ on: pointerMode === 'double' }" @click="togglePointerMode('double')">
          {{ pointerMode === 'double' ? '双击开' : '双击' }}
        </button>
        <button type="button" class="kbtn" :class="{ on: pointerMode === 'right_click' }" @click="togglePointerMode('right_click')">
          {{ pointerMode === 'right_click' ? '右键开' : '右键' }}
        </button>
        <button type="button" class="kbtn" :class="{ on: moreKeys }" :aria-expanded="moreKeys" @click="moreKeys = !moreKeys">
          {{ moreKeys ? '收起' : '更多键' }}
        </button>
      </div>
      <div class="key-rail extra-keys" v-if="moreKeys">
        <button type="button" class="kbtn" v-for="item in extraKeys" :key="item[0]" @click="sendKey(item[0])" :title="item[0]">
          {{ item[1] }}
        </button>
      </div>

      <!-- iMessage / Spotlight 风格主指令输入条 + 融合式「执行 / 急停」胶囊按钮 -->
      <div class="action-bar">
        <div class="input-shell">
          <input
            v-model="prompt"
            type="text"
            aria-label="操作指令"
            :placeholder="isRunning ? '正在执行，可先写下条指令' : '让 Freefall 操作电脑'"
            @keydown.enter.prevent="!$event.isComposing && !isRunning && handlePrimary()"
          />
          <button
            type="button"
            class="mic-btn"
            :class="{ recording: isRecording }"
            :disabled="transcribing"
            :title="isRecording ? '点击结束录音并转写' : '点击开始语音输入（降噪）'"
            :aria-label="isRecording ? '结束录音并转写' : '开始语音输入'"
            @click="toggleVoice"
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <rect x="9" y="2" width="6" height="12" rx="3" />
              <path d="M5 10a7 7 0 0 0 14 0" />
              <path d="M12 17v4" />
            </svg>
          </button>
        </div>

        <button
          type="button"
          class="primary-cta"
          :class="showAbort ? 'is-stop' : 'is-send'"
          :disabled="!connected || !device || device.status === 'offline' || (!showAbort && !frameSrc)"
          @click="handlePrimary"
        >
          <template v-if="showAbort">
            <svg width="13" height="13" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
              <rect x="5" y="5" width="14" height="14" rx="2.5" />
            </svg>
            <span>急停</span>
          </template>
          <template v-else>
            <span>执行</span>
          </template>
        </button>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import AppShelf from './AppShelf.vue'
import FullscreenButton from './FullscreenButton.vue'
import TouchPad from './TouchPad.vue'
import { useScreenViewport } from '../composables/useScreenViewport'
import { offsetPointer, type PadAction } from '../utils/touchpad'
import { api, type Approval, type DeviceDTO, type StreamStateDTO, type TaskRunDTO } from '../api/client'
import { WavVoiceRecorder } from '../utils/recorder'

const props = defineProps<{
  devices: DeviceDTO[]
  connected: boolean
  device: DeviceDTO | null
  displayId: number
  localPreview: boolean
  previewPaused: boolean
  networkMs: number | null
  streamState: StreamStateDTO | null
  frameSrc: string
  frameMeta: { srcWidth: number; srcHeight: number } | null
  isRunning: boolean
  liveTrace: string
  liveStep: number
  activeModelName: string
  activeModelStatus: 'none' | 'untested' | 'passed' | 'failed'
  activeProfileId: string | null
  pendingConfirm: Approval | null
  recentTasks: TaskRunDTO[]
}>()

const emit = defineEmits<{
  (e: 'toggle-preview'): void
  (e: 'select-device', id: string): void
  (e: 'open-app', id: string, windowToken?: string): void
  (e: 'change-display', displayId: number, quality: string): void
  (e: 'mouse', payload: { action: string; x: number; y: number; display_id: number; dx?: number; dy?: number }): void
  (e: 'key', key: string): void
  (e: 'direct-text', text: string, pressEnter: boolean, onSent: () => void): void
  (
    e: 'start-task',
    payload: {
      prompt: string
      mode: 'dry-run' | 'live'
      display_id: number
      input_type: 'text' | 'voice'
      confirmations: boolean
    }
  ): void
  (e: 'abort-task'): void
  (e: 'confirm-reply', allow: boolean): void
  (e: 'open-devices'): void
  (e: 'open-models'): void
  (e: 'request-pair'): void
  (e: 'toast', message: string): void
}>()

const viewportWrapRef = ref<HTMLDivElement | null>(null)
const viewport = ref<HTMLDivElement | null>(null)
const imgRef = ref<HTMLImageElement | HTMLCanvasElement | null>(null)
function drawVideo(frame: VideoFrame) {
  const canvas = imgRef.value
  if (!(canvas instanceof HTMLCanvasElement)) return
  if (canvas.width !== frame.displayWidth || canvas.height !== frame.displayHeight) {
    canvas.width = frame.displayWidth
    canvas.height = frame.displayHeight
    updateAspectRatio(props.frameMeta?.srcWidth, props.frameMeta?.srcHeight)
  }
  const context = canvas.getContext('2d', { alpha: false })
  if (!context) throw new Error('Canvas unavailable')
  context.drawImage(frame, 0, 0)
}
defineExpose({ drawVideo })
const {
  zoom,
  zoomLabel,
  zoomBadgeText,
  isFullscreen,
  rotated,
  imagePoint,
  isPinching,
  viewportStyle,
  frameBoxStyle,
  updateAspectRatio,
  exitFullscreen,
  toggleFullscreen,
  cycleZoom,
  resetZoom,
  shouldIgnoreClick,
} = useScreenViewport({
  containerRef: viewportWrapRef,
  viewportRef: viewport,
  imgRef,
  maxZoom: 3,
  zoomSteps: [1, 2, 3],
})
watch(
  () => props.frameMeta,
  (meta) => {
    if (meta && meta.srcWidth > 0 && meta.srcHeight > 0) {
      updateAspectRatio(meta.srcWidth, meta.srcHeight)
    }
  },
  { immediate: true }
)
const remainingApproval = ref(0)
watch(() => props.pendingConfirm?.expires, (expires, _, onCleanup) => {
  if (!expires) return
  const update = () => { remainingApproval.value = Math.max(0, Math.ceil(expires - Date.now() / 1000)) }
  update()
  const timer = window.setInterval(update, 500)
  onCleanup(() => window.clearInterval(timer))
}, { immediate: true })
const otherApproval = computed(() => props.devices.find(d => d.id !== props.device?.id && d.approval))
const switchOpen = ref(false)
const phrases = [
  { label: '继续', text: '继续完成当前任务，结束后告诉我验证结果。' },
  { label: '查进度', text: '汇报已完成的工作、剩余事项和当前阻塞。' },
  { label: '审查改动', text: '先只读审查本次改动，按严重程度列出问题和复现步骤。' },
  { label: '跑测试', text: '运行本次改动相关的测试并汇报结果。' },
]
const directInputRef = ref<HTMLTextAreaElement | null>(null)
const fsInputRef = ref<HTMLInputElement | null>(null)
const fsHudCollapsed = ref(false)
const fsInputOpen = ref(false)
const prompt = ref('')
const runMode = ref<'dry-run' | 'live'>('live')
const confirmations = ref(true)
const quality = ref<'eco' | 'standard' | 'hd'>('standard')
const pointerMode = ref<'click' | 'double' | 'right_click'>('click')
const voiceAutoSend = ref(false)
const isRecording = ref(false)
const transcribing = ref(false)
const lastInputType = ref<'text' | 'voice'>('text')
const ripple = ref<{ x: number; y: number; action: 'click' | 'double' | 'right_click'; id: number } | null>(null)
let rippleTimer: number | undefined
let rippleSeq = 0
const directTextOpen = ref(false)
const directTextVal = ref('')
const moreKeys = ref(false)
const extraKeys = [
  ['ctrl+a','全选'], ['ctrl+c','复制'], ['ctrl+v','粘贴'], ['ctrl+z','撤销'],
  ['tab','Tab'], ['shift+enter','换行'], ['ctrl+s','保存'], ['ctrl+f','查找'],
  ['left','←'], ['up','↑'], ['down','↓'], ['right','→'],
]
const editingPhrases = ref(false)
const phraseName = ref('')
const phraseKey = 'ffr.phrases.' + props.device?.user_id + '.' + props.device?.id
const customPhrases = ref<typeof phrases>([])
try {
  const saved = JSON.parse(localStorage.getItem(phraseKey) || '[]')
  if (Array.isArray(saved)) customPhrases.value = saved.filter(p => typeof p?.label === 'string' && typeof p?.text === 'string')
} catch { /* 损坏的偏好不影响直接输入 */ }

function insertPhrase(value: string) {
  const next = directTextVal.value ? directTextVal.value + '\n' + value : value
  if (next.length > 1000) return emit('toast', '超过 1000 字，请分段输入')
  directTextVal.value = next
  directInputRef.value?.focus()
}

function storePhrases(items: typeof phrases) {
  try {
    localStorage.setItem(phraseKey, JSON.stringify(items))
    customPhrases.value = items
    return true
  } catch {
    emit('toast', '浏览器存储不可用，未保存')
    return false
  }
}

function savePhrase() {
  const label = phraseName.value.trim()
  if (!label || !directTextVal.value.trim()) return
  if ([...phrases, ...customPhrases.value].some(p => p.label === label)) return emit('toast', '名称已使用，请换一个')
  if (storePhrases([{ label, text: directTextVal.value }, ...customPhrases.value])) {
    phraseName.value = ''
    editingPhrases.value = false
    emit('toast', '已存入此电脑的常用语')
  }
}
const historyOpen = ref(false)
const traceExpanded = ref(false)

const padOpen = ref(false)
const cursor = ref({ x: 0.5, y: 0.5 })
let pendingMove = 0

function cancelMove() {
  cancelAnimationFrame(pendingMove)
  pendingMove = 0
}

onBeforeUnmount(() => {
  cancelMove()
  window.clearTimeout(rippleTimer)
})
watch(isFullscreen, (active) => {
  if (!active) {
    fsHudCollapsed.value = false
    fsInputOpen.value = false
  }
})
watch([() => props.device?.id, () => props.displayId, () => !!props.frameSrc, () => props.device?.status === 'offline'], () => {
  cancelMove()
  window.clearTimeout(rippleTimer)
  ripple.value = null
  padOpen.value = false
  fsInputOpen.value = false
  resetZoom()
  cursor.value = { x: 0.5, y: 0.5 }
  pointerMode.value = 'click'
})

function sendAtPointer(action: PadAction | 'scroll' | 'move', dy = 0) {
  cancelMove()
  if (!props.frameSrc || !props.device || props.device.status === 'offline') return
  emit('mouse', { action, ...cursor.value, display_id: props.displayId, dy })
}

function movePad(dx: number, dy: number) {
  const meta = props.frameMeta
  if (!meta || meta.srcWidth <= 0 || meta.srcHeight <= 0) return
  cursor.value = offsetPointer(cursor.value, dx, dy, meta.srcWidth, meta.srcHeight)
  if (!pendingMove) pendingMove = requestAnimationFrame(() => sendAtPointer('move'))
}

let lastWheelAt = 0
const recorder = new WavVoiceRecorder()

const qualities = [
  { id: 'eco' as const, label: '省流' },
  { id: 'standard' as const, label: '标准' },
  { id: 'hd' as const, label: '高清' },
]

const qualityLabelMap: Record<'eco' | 'standard' | 'hd', string> = {
  eco: '省流',
  standard: '标准',
  hd: '高清',
}

const currentQualityLabel = computed(() => qualityLabelMap[quality.value])

const effectiveQualityLabel = computed(() => {
  const eff = props.streamState?.effectiveQuality || quality.value
  return qualityLabelMap[eff]
})

function isAdaptedTo(id: 'eco' | 'standard' | 'hd'): boolean {
  return Boolean(props.streamState?.adapted && props.streamState.effectiveQuality === id && quality.value !== id)
}

const latencyTone = computed(() => {
  const ms = props.networkMs
  if (ms == null) return ''
  if (ms <= 80) return 'lat-good'
  if (ms <= 180) return 'lat-mid'
  return 'lat-slow'
})

const streamDetailLine = computed(() => {
  if (!props.device || !props.frameSrc) return ''
  const parts: string[] = []
  if (props.streamState) {
    parts.push(props.streamState.codec === 'h264' ? 'H.264 硬编码' : 'WebP 兼容')
    parts.push(props.streamState.remote ? '公网链路' : '局域网直连')
    if (props.streamState.adapted) {
      parts.push(`弱网暂用${effectiveQualityLabel.value}`)
    }
  }
  if (props.networkMs != null) parts.push(`往返 ${props.networkMs}ms`)
  return parts.join(' · ')
})

const streamTooltip = computed(() => {
  if (!props.device) return '选择设备'
  return streamDetailLine.value ? `${props.device.name} · ${streamDetailLine.value}` : props.device.name
})

function lightHaptic() {
  try {
    if (navigator.vibrate && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      navigator.vibrate(6)
    }
  } catch {
    // 忽略不支持触觉反馈的环境
  }
}

function cycleQuality() {
  const order: Array<'eco' | 'standard' | 'hd'> = ['eco', 'standard', 'hd']
  const next = order[(order.indexOf(quality.value) + 1) % order.length]
  setQuality(next)
}

function toggleFsPad() {
  padOpen.value = !padOpen.value
  if (padOpen.value) fsInputOpen.value = false
}

async function toggleFsInput() {
  fsInputOpen.value = !fsInputOpen.value
  if (fsInputOpen.value) {
    padOpen.value = false
    await nextTick()
    fsInputRef.value?.focus()
  }
}

function insertFsPhrase(value: string) {
  const next = directTextVal.value ? directTextVal.value + '\n' + value : value
  if (next.length > 1000) return emit('toast', '超过 1000 字，请分段输入')
  directTextVal.value = next
  fsInputRef.value?.focus()
}

function submitFsText(pressEnter: boolean) {
  if (!props.frameSrc || !props.connected) return emit('toast', '等待画面恢复后再输入')
  const text = directTextVal.value
  if (!text) return
  emit('direct-text', text, pressEnter, () => {
    lightHaptic()
    directTextVal.value = ''
    fsInputOpen.value = false
    emit('toast', pressEnter ? '已输入并回车' : '已输入到远程窗口')
  })
}

const shelf = ref<InstanceType<typeof AppShelf> | null>(null)
let lastSubmit = -Infinity
const showAbort = computed(() => props.isRunning)
let generation = 0
function cancelVoice() {
  ++generation
  if (isRecording.value) void recorder.stop()
  isRecording.value = false
}
onBeforeUnmount(cancelVoice)
watch(() => props.connected && !!props.frameSrc, ready => { if (!ready) cancelVoice() })

const pointerModeLabel = computed(() => {
  if (pointerMode.value === 'right_click') return '下一次右键'
  if (pointerMode.value === 'double') return '下一次双击'
  return '左键直控'
})

const modelDotClass = computed(() => {
  if (props.activeModelStatus === 'passed') return 'online'
  if (props.activeModelStatus === 'failed') return 'danger'
  return 'busy'
})

const currentDisplayLabel = computed(() => {
  const list = props.device?.displays || []
  const found = list.find((d) => d.display_id === props.displayId) || list[0]
  if (!found) return '主屏'
  return found.is_main ? '主屏' : `副屏 ${found.display_id}`
})

function taskDotClass(status: TaskRunDTO['status']): string {
  if (status === 'succeeded') return 'online'
  if (status === 'failed' || status === 'aborted') return 'danger'
  return 'busy'
}

function cycleDisplay() {
  const list = props.device?.displays || []
  if (list.length <= 1) {
    emit('toast', '当前设备仅检测到 1 块显示器')
    return
  }
  const idx = list.findIndex((d) => d.display_id === props.displayId)
  const next = list[(idx + 1) % list.length]
  emit('change-display', next.display_id, quality.value)
}

function setQuality(q: 'eco' | 'standard' | 'hd') {
  quality.value = q
  emit('change-display', props.displayId, q)
}

function togglePointerMode(mode: 'double' | 'right_click') {
  pointerMode.value = pointerMode.value === mode ? 'click' : mode
}

function onScreenClick(ev: MouseEvent, action: string) {
  if (shouldIgnoreClick(ev)) return
  if (!props.device || props.device.status === 'offline' || !imgRef.value) return
  const rect = imgRef.value.getBoundingClientRect()
  if (rect.width <= 0 || rect.height <= 0) return
  const point = imagePoint(rect, ev.clientX, ev.clientY)
  const nx = Math.max(0, Math.min(1, point.x))
  const ny = Math.max(0, Math.min(1, point.y))
  cancelMove()
  cursor.value = { x: nx, y: ny }
  const kind: 'click' | 'double' | 'right_click' =
    action === 'right_click' ? 'right_click' : action === 'double' ? 'double' : 'click'
  ripple.value = { x: nx * 100, y: ny * 100, action: kind, id: ++rippleSeq }
  window.clearTimeout(rippleTimer)
  rippleTimer = window.setTimeout(() => {
    ripple.value = null
  }, kind === 'double' ? 460 : 380)
  lightHaptic()
  emit('mouse', { action, x: nx, y: ny, display_id: props.displayId })
  if (pointerMode.value !== 'click') {
    pointerMode.value = 'click'
  }
}

function onScreenWheel(ev: WheelEvent) {
  if (zoom.value > 1) return
  ev.preventDefault()
  if (!props.device || props.device.status === 'offline' || !imgRef.value) return
  const now = Date.now()
  if (now - lastWheelAt < 75) return
  lastWheelAt = now
  const rect = imgRef.value.getBoundingClientRect()
  if (rect.width <= 0 || rect.height <= 0) return
  const point = imagePoint(rect, ev.clientX, ev.clientY)
  const nx = Math.max(0, Math.min(1, point.x))
  const ny = Math.max(0, Math.min(1, point.y))
  const dy = ev.deltaY === 0 ? 0 : ev.deltaY > 0 ? -3 : 3
  const dx = ev.deltaX === 0 ? 0 : ev.deltaX > 0 ? -2 : 2
  if (dx === 0 && dy === 0) return
  cancelMove()
  cursor.value = { x: nx, y: ny }
  emit('mouse', { action: 'scroll', x: nx, y: ny, display_id: props.displayId, dx, dy })
}

function sendQuickScroll(dy: number) {
  if (!props.frameSrc || !props.device || props.device.status === 'offline') {
    emit('toast', '请等待设备画面恢复')
    return
  }
  cursor.value = { x: 0.5, y: 0.5 }
  emit('mouse', { action: 'scroll', x: 0.5, y: 0.5, display_id: props.displayId, dx: 0, dy })
}

function sendKey(key: string) {
  if (!props.frameSrc || !props.device || props.device.status === 'offline') {
    emit('toast', '请等待设备画面恢复')
    return
  }
  emit('key', key)
}

async function toggleDirectText() {
  if (!props.frameSrc || !props.device || props.device.status === 'offline') {
    emit('toast', '请等待设备画面恢复')
    return
  }
  directTextOpen.value = !directTextOpen.value
  if (directTextOpen.value) {
    await nextTick()
    directInputRef.value?.focus()
  }
}

function submitDirectText(pressEnter: boolean) {
  if (!props.frameSrc || !props.connected) return emit('toast', '等待画面恢复后再输入')
  const text = directTextVal.value
  if (!text) {
    emit('toast', '请先输入要注入的文字')
    return
  }
  emit('direct-text', text, pressEnter, () => {
    emit('toast', '已发送，请在画面确认输入结果')
    directTextVal.value = ''
    directTextOpen.value = false
    editingPhrases.value = false
  })
}

function reusePrompt(text: string) {
  prompt.value = text
  historyOpen.value = false
}

function handlePrimary() {
  if (!props.connected) return emit('toast', '连接已断开，操作未发送')
  if (!showAbort.value && !props.frameSrc) return emit('toast', '请等待实时画面')
  if (showAbort.value) {
    emit('abort-task')
    return
  }
  const text = prompt.value.trim()
  if (!text) {
    emit('toast', '请输入操作指令，或点击麦克风语音输入')
    return
  }
  if (performance.now() - lastSubmit < 1000) return
  const shortcut = runMode.value === 'live' ? shelf.value?.command(text) : undefined
  if (shortcut === false) return
  if (shortcut) {
    prompt.value = ''
    lastSubmit = performance.now()
    lastInputType.value = 'text'
    return
  }
  if (!props.activeProfileId) {
    emit('toast', '请先配置模型。直接向应用输字可点「发指令」')
    return
  }
  if (props.device?.status !== 'online') return emit('toast', '请等待电脑可用后再试')
  lastSubmit = performance.now()
  emit('start-task', {
    prompt: text,
    mode: runMode.value,
    display_id: props.displayId,
    input_type: lastInputType.value,
    confirmations: runMode.value === 'live' ? confirmations.value : false,
  })
  prompt.value = ''
  lastInputType.value = 'text'
}

async function toggleVoice() {
  const version = generation
  if (!props.frameSrc || !props.connected) return emit('toast', '请等待实时画面')
  if (isRecording.value) {
    isRecording.value = false
    transcribing.value = true
    try {
      const { blob, durationMs } = await recorder.stop()
      if (version !== generation) return
      if (durationMs < 350) {
        emit('toast', '录音时间太短，请再试一次')
        return
      }
      const res = await api.transcribeVoice(blob, props.activeProfileId || undefined)
      if (version !== generation) return
      if (!res.text) {
        emit('toast', '未识别到清晰语音，请靠近麦克风重试')
        return
      }
      prompt.value = res.text
      lastInputType.value = 'voice'
      if (voiceAutoSend.value && !props.isRunning && props.device && props.device.status !== 'offline') {
        handlePrimary()
      } else {
        emit('toast', `已识别（${res.latency_ms}ms），确认无误后点「执行」`)
      }
    } catch (err) {
      emit('toast', err instanceof Error ? err.message : '语音转写失败')
    } finally {
      transcribing.value = false
    }
    return
  }

  try {
    await recorder.start()
    if (version !== generation) { await recorder.stop(); return }
    isRecording.value = true
    emit('toast', '正在录音（已开启回声消除与降噪），说完再点一次麦克风结束')
  } catch (err) {
    emit('toast', err instanceof Error ? err.message : '无法开启麦克风')
  }
}
</script>

<style scoped>
.switcher {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(155px, 1fr));
  gap: 6px;
  padding: 10px 14px;
  border-bottom: 1px solid var(--separator);
  background: var(--surface);
}
.switcher-telemetry {
  grid-column: 1 / -1;
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 6px 10px;
  border-radius: 9px;
  background: var(--surface-secondary);
  color: var(--muted);
  font-size: 11.5px;
  font-weight: 500;
  line-height: 1.4;
}
.switcher button {
  display: flex;
  gap: 8px;
  align-items: center;
  min-width: 0;
  padding: 0 12px;
  min-height: 40px;
  background: var(--surface-secondary);
  border-radius: 11px;
  font-size: 13px;
  color: var(--muted);
  transition: background-color 0.15s var(--ease-apple), color 0.15s var(--ease-apple);
}
.switcher button:hover { background: var(--surface-tertiary); color: var(--fg); }
.switcher b { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; margin-right: auto; font-weight: 600; color: var(--fg); }
.switcher span { flex: none; font-size: 12px; }
.switcher button[aria-pressed=true] { color: var(--accent-text); background: var(--accent-dim); }
.switcher button[aria-pressed=true] b { color: var(--accent-text); }
.pad-wrap { padding: 0 14px 8px; }
.snippets { display: flex; gap: 6px; overflow-x: auto; scrollbar-width: none; }
.direct-target, .counter { font-size: 12px; color: var(--muted); }
.counter { margin-right: auto; }
.stage-shell .direct-bar { display: grid; grid-template-columns: minmax(0, 1fr); gap: 8px; }
.stage-shell textarea.direct-input { height: auto; padding: 10px 12px; font-size: 16px; resize: vertical; line-height: 1.45; }
.stage-shell .direct-btn, .snippets .kbtn { min-height: 36px; flex-shrink: 0; }

.stage-shell {
  display: flex;
  flex-direction: column;
  overflow: hidden;
  min-height: 560px;
  min-width: 0;
  max-width: 100%;
}

.stage-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 12px 16px;
  border-bottom: 1px solid var(--separator);
  flex-wrap: wrap;
}

.pill-group {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.dynamic-pill,
.disp-pill {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  height: 32px;
  padding: 0 12px;
  border-radius: 999px;
  background: var(--surface-secondary);
  color: var(--fg);
  font-size: 12.5px;
  font-weight: 600;
  white-space: nowrap;
  transition: background-color 0.16s var(--ease-apple);
}

.dynamic-pill:hover,
.disp-pill:hover {
  background: var(--surface-tertiary);
}

.pill-dev-name {
  max-width: 150px;
  overflow: hidden;
  text-overflow: ellipsis;
}

.pill-sep {
  width: 1px;
  height: 11px;
  background: var(--separator-strong);
}

.pill-lat {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--muted);
  flex-shrink: 0;
}

.pill-lat.lat-good,
.fs-lat.lat-good {
  color: var(--ok-text);
}

.pill-lat.lat-mid,
.fs-lat.lat-mid {
  color: var(--warn-text);
}

.pill-lat.lat-slow,
.fs-lat.lat-slow {
  color: var(--danger-text);
}

.watcher-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 32px;
  padding: 0 11px;
  border-radius: 999px;
  background: var(--ok-dim);
  color: var(--ok-text);
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
}

.watcher-pill.control {
  background: var(--warn-dim);
  color: var(--warn-text);
}

/* Apple 标准分段控制器 */
.apple-seg {
  display: inline-flex;
  align-items: center;
  background: var(--fill-track);
  border-radius: 999px;
  padding: 2.5px;
  gap: 2px;
}

.apple-seg button {
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  font-size: 12px;
  font-weight: 500;
  padding: 4px 11px;
  border-radius: 999px;
  color: var(--muted);
  white-space: nowrap;
  transition: background-color 0.18s var(--ease-apple), color 0.18s var(--ease-apple), box-shadow 0.18s var(--ease-apple);
}

.apple-seg button.adapted {
  color: var(--warn-text);
  font-weight: 600;
}

.adapt-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--warn);
  flex-shrink: 0;
  box-shadow: 0 0 0 2px var(--warn-dim);
}

.apple-seg button.on {
  background: var(--fill-pill);
  color: var(--fg);
  font-weight: 600;
  box-shadow: var(--shadow-seg);
}

.mode-seg button.is-dry {
  color: var(--accent-text);
}

.mode-seg button.is-live {
  color: var(--ok-text);
}

/* 远程屏幕显示区域（外留 Apple 留白框，内为深黑显示画布） */
.viewport-wrap {
  padding: 12px 14px 0;
  flex: 1;
  display: flex;
}

.viewport {
  position: relative;
  flex: 1;
  min-height: 310px;
  border-radius: var(--radius-lg);
  background: var(--stage-canvas);
  box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.08);
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  user-select: none;
}

.screen-frame-box {
  position: relative;
  display: inline-flex;
  max-width: 100%;
  max-height: 58dvh;
  line-height: 0;
}

.screen-img {
  display: block;
  max-width: 100%;
  max-height: 58dvh;
  width: auto;
  height: auto;
  cursor: crosshair;
}

.viewport-empty {
  padding: 40px 24px;
  text-align: center;
  color: #aeaeb2;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
}

.empty-glyph {
  color: #aeaeb2;
  margin-bottom: 2px;
}

.empty-title {
  font-family: var(--font-display);
  font-size: 16px;
  font-weight: 600;
  color: #f5f5f7;
  letter-spacing: -0.015em;
}

.empty-sub {
  font-size: 13px;
  max-width: 340px;
  line-height: 1.55;
  color: #aeaeb2;
}

.empty-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 8px;
}

.empty-dark-outline {
  background: rgba(255, 255, 255, 0.14);
  color: #f5f5f7;
}

.empty-dark-outline:hover:not(:disabled) {
  background: rgba(255, 255, 255, 0.22);
}

.tap-ripple {
  position: absolute;
  width: 24px;
  height: 24px;
  margin-left: -12px;
  margin-top: -12px;
  border-radius: 50%;
  border: 2px solid #409cff;
  background: rgba(64, 156, 255, 0.16);
  pointer-events: none;
  animation: pop 0.36s var(--ease-apple) forwards;
}

.tap-ripple.is-right_click {
  border-color: #ff9f0a;
  background: rgba(255, 159, 10, 0.2);
}

.tap-ripple.is-double {
  border-color: #30d158;
  background: rgba(48, 209, 88, 0.14);
  animation: pop-double 0.45s var(--ease-apple) forwards;
}

.tap-ripple.is-double::after {
  content: '';
  position: absolute;
  inset: -4px;
  border-radius: 50%;
  border: 1.5px solid #30d158;
  animation: pop 0.42s 0.06s var(--ease-apple) forwards;
}

@keyframes pop {
  from { transform: scale(0.35); opacity: 1; }
  to { transform: scale(1.65); opacity: 0; }
}

@keyframes pop-double {
  0% { transform: scale(0.35); opacity: 1; }
  45% { transform: scale(1.1); opacity: 0.9; }
  100% { transform: scale(1.75); opacity: 0; }
}

.pad-pointer {
  position: absolute;
  pointer-events: none;
  transform: translate(-1px, -1px);
  filter: drop-shadow(0 1px 2px #0008);
}

.vp-meta {
  margin: 8px 14px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  color: var(--muted);
  font-size: 12px;
}

.vp-left,
.vp-right {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.vp-badge {
  margin-right: auto;
  padding-left: 2px;
  white-space: nowrap;
}

.vp-mode-pill,
.vp-adapt-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 28px;
  padding: 0 10px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 600;
  white-space: nowrap;
  flex-shrink: 0;
}

.vp-mode-pill {
  background: var(--accent-dim);
  color: var(--accent-text);
}

.vp-adapt-pill {
  background: var(--warn-dim);
  color: var(--warn-text);
}

.vp-res {
  font-size: 11.5px;
  color: var(--muted);
  white-space: nowrap;
}

.scroll-pair {
  display: inline-flex;
  align-items: center;
  border-radius: 10px;
  background: var(--surface-secondary);
  overflow: hidden;
  border: 1px solid var(--separator);
}

.vp-scroll-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 34px;
  padding: 0 10px;
  font-size: 12px;
  font-weight: 600;
  color: var(--fg);
  transition: background-color 0.14s var(--ease-apple), color 0.14s var(--ease-apple);
}

.vp-scroll-btn + .vp-scroll-btn {
  border-left: 1px solid var(--separator);
}

.vp-scroll-btn:hover {
  background: var(--accent-dim);
  color: var(--accent-text);
}

.vp-scroll-btn:active {
  background: var(--surface-tertiary);
}

.vp-mini-btn, .pad-toggle {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 36px;
  padding: 0 10px;
  font-weight: 600;
  border-radius: 10px;
  color: var(--fg);
  background: var(--surface-secondary);
  transition: background-color 0.14s var(--ease-apple), color 0.14s var(--ease-apple);
}

.pad-toggle[aria-expanded="true"], .vp-mini-btn:hover, .pad-toggle:hover {
  color: var(--accent-text);
  background: var(--accent-dim);
}

/* 高危审批横幅 */
.approval-bar {
  margin: 12px 14px 0;
  padding: 12px 14px;
  border-radius: var(--radius-lg);
  background: var(--warn-dim);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.approval-head {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--warn-text);
}

.approval-title {
  font-size: 13px;
  font-weight: 600;
}

.approval-btns {
  display: grid;
  grid-template-columns: 1fr 1.2fr;
  gap: 8px;
}

.btn-amber {
  height: 36px;
  border-radius: 999px;
  background: #b25000;
  color: #ffffff;
  font-size: 13.5px;
  font-weight: 600;
  transition: opacity 0.15s var(--ease-apple);
}

.btn-amber:hover {
  opacity: 0.92;
}

/* 直接输字栏 */
.direct-bar {
  margin: 10px 14px 0;
  padding: 10px 12px;
  border-radius: var(--radius-lg);
  background: var(--surface-secondary);
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.direct-input {
  flex: 1;
  min-width: 180px;
  height: 36px;
  background: var(--surface);
}

.direct-actions {
  display: flex;
  align-items: center;
  gap: 6px;
}

.direct-btn {
  height: 34px;
  padding: 0 12px;
  font-size: 12.5px;
}

.direct-actions .btn-outline {
  background: var(--surface);
  border: 1px solid var(--separator-strong);
}

.direct-close {
  width: 30px;
  height: 30px;
  border-radius: 999px;
  color: var(--muted);
  font-size: 18px;
  display: grid;
  place-items: center;
}

.direct-close:hover {
  background: var(--surface);
  color: var(--fg);
}

/* 底部控制坞 */
.control-dock {
  padding: 12px 14px max(14px, env(safe-area-inset-bottom));
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
  max-width: 100%;
}

.trace-line {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 7px 12px;
  border-radius: var(--radius-md);
  background: var(--surface-secondary);
  font-size: 12.5px;
  color: var(--muted);
}

.trace-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.trace-msg {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.trace-right {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.trace-step {
  font-size: 12px;
  font-weight: 600;
  color: var(--accent-text);
}

.history-toggle {
  font-size: 12px;
  font-weight: 500;
  padding: 3px 10px;
  border-radius: 999px;
  background: var(--surface);
  color: var(--muted);
}

.history-toggle.on {
  background: var(--accent-dim);
  color: var(--accent-text);
  font-weight: 600;
}

.history-list {
  display: flex;
  flex-direction: column;
  border-radius: var(--radius-md);
  background: var(--surface-secondary);
  overflow: hidden;
}

.history-item {
  position: relative;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 12px;
  min-width: 0;
}

.history-item + .history-item::before {
  content: '';
  position: absolute;
  top: 0;
  left: 28px;
  right: 12px;
  height: 1px;
  background: var(--separator);
}

.history-text {
  flex: 1;
  min-width: 0;
}

.history-prompt {
  font-size: 12.5px;
  font-weight: 500;
  color: var(--fg);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.history-sub {
  font-size: 11.5px;
  color: var(--muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.history-reuse {
  font-size: 12px;
  font-weight: 600;
  color: var(--accent-text);
  padding: 4px 10px;
  border-radius: 999px;
  background: var(--surface);
  flex-shrink: 0;
}

.history-reuse:hover {
  background: var(--accent-dim);
}

.meta-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.meta-chip,
.model-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 30px;
  font-size: 12px;
  font-weight: 500;
  padding: 0 11px;
  border-radius: 999px;
  background: var(--surface-secondary);
  color: var(--muted);
  transition: background-color 0.16s var(--ease-apple), color 0.16s var(--ease-apple);
}

.meta-chip:hover,
.model-chip:hover {
  background: var(--surface-tertiary);
  color: var(--fg);
}

.meta-chip.on {
  background: var(--accent-dim);
  color: var(--accent-text);
  font-weight: 600;
}

.model-chip {
  margin-left: auto;
  color: var(--fg);
  font-weight: 500;
}

/* Apple Magic Keyboard 风格快捷按键排 */
.key-rail {
  display: grid;
  grid-template-columns: repeat(8, 1fr);
  gap: 6px;
}

@media (max-width: 560px) {
  .key-rail {
    grid-template-columns: repeat(4, 1fr);
  }
}

.kbtn {
  height: 34px;
  border-radius: 9px;
  background: var(--surface);
  border: 1px solid var(--separator);
  box-shadow: var(--shadow-key);
  color: var(--fg);
  font-size: 12px;
  font-weight: 500;
  transition: background-color 0.14s var(--ease-apple), color 0.14s var(--ease-apple), border-color 0.14s var(--ease-apple), transform 0.1s var(--ease-apple);
}

:root[data-theme='dark'] .kbtn {
  background: var(--surface-secondary);
  border-color: rgba(255, 255, 255, 0.08);
}

.kbtn:hover {
  background: var(--surface-secondary);
  border-color: var(--separator-strong);
}

:root[data-theme='dark'] .kbtn:hover {
  background: var(--surface-tertiary);
}

.kbtn:active {
  transform: translateY(1px);
  box-shadow: none;
}

.kbtn.on {
  background: var(--accent);
  border-color: transparent;
  color: #ffffff;
  font-weight: 600;
  box-shadow: none;
}

/* iMessage / Spotlight 风格主指令条 */
.action-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.input-shell {
  flex: 1;
  min-width: 0;
  height: 46px;
  border-radius: 23px;
  background: var(--input-bg);
  border: 1px solid transparent;
  padding: 0 6px 0 16px;
  display: flex;
  align-items: center;
  gap: 8px;
  transition: background-color 0.16s var(--ease-apple), border-color 0.16s var(--ease-apple), box-shadow 0.16s var(--ease-apple);
}

.input-shell:focus-within {
  background: var(--input-focus-bg);
  border-color: var(--accent);
  box-shadow: 0 0 0 3.5px var(--accent-ring);
}

.input-shell input {
  width: 100%;
  min-width: 0;
  font-size: 16px;
  color: var(--fg);
}

.input-shell input::placeholder {
  color: var(--dim);
  opacity: 1;
}

.input-shell input:focus {
  outline: none;
}

.mic-btn {
  width: 34px;
  height: 34px;
  border-radius: 50%;
  background: var(--surface);
  color: var(--accent-text);
  display: grid;
  place-items: center;
  flex-shrink: 0;
  transition: background-color 0.16s var(--ease-apple), color 0.16s var(--ease-apple), box-shadow 0.16s var(--ease-apple);
}

.mic-btn:hover:not(:disabled) {
  background: var(--accent-dim);
}

.mic-btn.recording {
  background: var(--danger);
  color: #ffffff;
  box-shadow: 0 0 0 4px var(--danger-dim);
}

.primary-cta {
  height: 46px;
  min-width: 82px;
  padding: 0 18px;
  border-radius: 23px;
  color: #ffffff;
  font-size: 14px;
  font-weight: 600;
  letter-spacing: -0.01em;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  flex-shrink: 0;
  transition: background-color 0.16s var(--ease-apple), transform 0.12s var(--ease-apple);
}

.primary-cta:active:not(:disabled) {
  transform: scale(0.97);
}

.primary-cta.is-send {
  background: var(--accent);
}

.primary-cta.is-send:hover:not(:disabled) {
  background: var(--accent-hover);
}

.primary-cta.is-stop {
  background: var(--danger);
}

.primary-cta.is-stop:hover:not(:disabled) {
  background: var(--danger-hover);
}

@media (max-width: 860px), (pointer: coarse) and (max-height: 500px) and (max-width: 1024px) {
  .primary-cta.is-stop { display: none; }
  .stage-shell {
    min-height: 0;
  }

  .stage-top {
    padding: 10px 12px;
  }

  .pill-group {
    flex-wrap: wrap;
  }

  .pill-dev-name {
    max-width: 120px;
  }

  .viewport-wrap {
    padding: 10px 10px 0;
  }

  .viewport {
    min-height: clamp(166px, 52vw, 270px);
  }

  .control-dock {
    padding: 10px 10px max(12px, env(safe-area-inset-bottom));
    gap: 8px;
  }

  /* 手机端执行策略条压缩为单行横向滑动，不把模型胶囊孤零零挤到第二行 */
  .meta-bar {
    flex-wrap: nowrap;
    overflow-x: auto;
    scrollbar-width: none;
    gap: 6px;
    padding-bottom: 1px;
  }

  .meta-bar::-webkit-scrollbar {
    display: none;
  }

  .meta-bar > * {
    flex-shrink: 0;
  }

  .meta-chip,
  .model-chip {
    padding: 0 9px;
    font-size: 11.5px;
  }

  .model-chip {
    margin-left: auto;
    max-width: 140px;
  }

  .model-chip span:last-child {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .kbtn {
    height: 38px;
  }
}
.snippets .kbtn { padding: 0 12px; background: var(--surface); }
@media (max-width: 560px) {
  .stage-top { padding: 8px 10px; gap: 6px; }
  .pill-group { gap: 4px; flex: 1; flex-wrap: nowrap; }
  .dynamic-pill { min-width: 0; height: 36px; padding: 0 9px; gap: 5px; }
  .disp-pill { flex: none; padding: 0 7px; height: 36px; gap: 4px; }
  .pill-sep { display: none; }
  .pill-lat { font-size: 11px; }
  .stage-top .apple-seg button { min-height: 30px; padding: 4px 8px; }
  .stage-shell .direct-btn { padding: 0 10px; }
  .direct-actions { flex-wrap: wrap; }
  .snippets .kbtn { padding: 0 9px; }
  .vp-meta { gap: 6px; margin: 8px 10px; }
  .vp-meta .vp-mini-btn, .vp-meta .pad-toggle { min-height: 36px; padding: 0 9px; gap: 4px; }
  .vp-scroll-btn { min-height: 34px; padding: 0 9px; }
  .vp-meta .vp-badge { display: none; }
}
@media (max-width: 355px) {
  .pill-lat { display: none; }
  .stage-top .apple-seg button { padding: 4px 6px; }
  .stage-top:has(.disp-pill) .apple-seg { width: 100%; }
  .stage-top:has(.disp-pill) .apple-seg button { flex: 1; }
  .counter { display: none; }
}
.viewport, .screen-img {
  touch-action: pan-x pan-y;
  -webkit-touch-callout: none;
  -webkit-user-select: none;
}
.viewport.pinching,
.viewport.pinching .screen-img {
  touch-action: none;
}
.viewport.magnified {
  display: block;
  overflow: auto;
  min-height: 0;
  overscroll-behavior: contain;
  -webkit-overflow-scrolling: touch;
}
.magnified .screen-frame-box { display: block; max-width: none; max-height: none; }
.magnified .screen-img { max-height: none; width: 100%; touch-action: pan-x pan-y; }

/* ===== 全屏影院播放层（原生 Fullscreen + iOS 全视口回退通用） ===== */
.viewport-wrap.is-fullscreen {
  position: fixed;
  inset: 0;
  z-index: 85;
  overflow: hidden;
  padding: 0;
  width: 100vw;
  height: 100dvh;
  background: #000000;
  display: flex;
  flex-direction: column;
  overscroll-behavior: none;
}

.viewport-wrap.is-fullscreen .viewport {
  border-radius: 0;
  min-height: 0;
  width: 100%;
  height: 100%;
  background: #000000;
  overscroll-behavior: none;
}

.viewport-wrap.is-fullscreen .viewport:not(.magnified) .screen-frame-box {
  max-width: 100%;
  max-height: 100%;
}

.viewport-wrap.is-fullscreen .viewport:not(.magnified) .screen-img {
  width: 100%;
  height: 100%;
  max-width: 100%;
  max-height: 100%;
}

.fs-hud {
  position: absolute;
  top: max(12px, var(--fs-top));
  right: max(12px, var(--fs-right));
  z-index: 95;
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 5px 7px;
  border-radius: 999px;
  background: rgba(28, 28, 30, 0.78);
  backdrop-filter: saturate(180%) blur(20px);
  -webkit-backdrop-filter: saturate(180%) blur(20px);
  border: 1px solid rgba(255, 255, 255, 0.14);
  box-shadow: 0 8px 28px rgba(0, 0, 0, 0.45);
  max-width: calc(100% - 24px - var(--fs-left) - var(--fs-right));
  overflow-x: auto;
  scrollbar-width: none;
}

.fs-hud.collapsed {
  padding: 4px;
  background: rgba(28, 28, 30, 0.58);
}

.fs-hud::-webkit-scrollbar {
  display: none;
}

.fs-collapse-btn {
  width: 32px;
  padding: 0;
  background: rgba(255, 255, 255, 0.08);
}

.fs-expand-pill {
  height: 32px;
  padding: 0 10px;
  gap: 5px;
  background: rgba(255, 255, 255, 0.14);
}

.fs-device-tag {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 0 8px 0 4px;
  color: rgba(245, 245, 247, 0.88);
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
}

.fs-lat {
  font-size: 11px;
  font-weight: 600;
  opacity: 0.92;
}

.fs-hud-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  height: 32px;
  padding: 0 11px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.12);
  color: #f5f5f7;
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
  flex-shrink: 0;
  transition: background-color 0.15s var(--ease-apple);
}

.fs-hud-btn:hover {
  background: rgba(255, 255, 255, 0.22);
}

.fs-hud-btn.on {
  background: var(--accent);
  color: #ffffff;
}

.fs-hud-btn.fs-exit {
  background: rgba(255, 255, 255, 0.2);
}

.fs-input-drawer {
  position: absolute;
  left: max(12px, var(--fs-left));
  right: max(12px, var(--fs-right));
  bottom: max(12px, var(--fs-bottom));
  z-index: 94;
  max-width: 560px;
  margin: 0 auto;
  border-radius: var(--radius-lg);
  background: rgba(28, 28, 30, 0.88);
  backdrop-filter: saturate(180%) blur(20px);
  -webkit-backdrop-filter: saturate(180%) blur(20px);
  padding: 10px;
  border: 1px solid rgba(255, 255, 255, 0.14);
  box-shadow: 0 12px 34px rgba(0, 0, 0, 0.48);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.fs-quick-keys {
  display: flex;
  align-items: center;
  gap: 6px;
  overflow-x: auto;
  scrollbar-width: none;
}

.fs-quick-keys::-webkit-scrollbar {
  display: none;
}

.fs-key-btn {
  flex: none;
  height: 32px;
  padding: 0 11px;
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.12);
  color: #f5f5f7;
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
  transition: background-color 0.14s var(--ease-apple);
}

.fs-key-btn:hover {
  background: rgba(255, 255, 255, 0.22);
}

.fs-key-btn.on {
  background: var(--accent);
  color: #ffffff;
}

.fs-key-btn.phrase {
  background: rgba(64, 156, 255, 0.22);
  color: #8cc4ff;
}

.fs-input-row {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.fs-text-input {
  flex: 1;
  min-width: 0;
  height: 40px;
  padding: 0 14px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.13);
  border: 1px solid rgba(255, 255, 255, 0.12);
  color: #f5f5f7;
  font-size: 16px;
}

.fs-text-input::placeholder {
  color: rgba(235, 235, 245, 0.56);
}

.fs-text-input:focus {
  border-color: var(--accent-text);
  background: rgba(255, 255, 255, 0.18);
}

.fs-send-sub {
  height: 40px;
  padding: 0 13px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.16);
  color: #f5f5f7;
  font-size: 12.5px;
  font-weight: 600;
  white-space: nowrap;
  flex-shrink: 0;
}

.fs-send-main {
  height: 40px;
  padding: 0 15px;
  font-size: 13px;
  white-space: nowrap;
  flex-shrink: 0;
}

.fs-pad-drawer {
  position: absolute;
  left: max(12px, var(--fs-left));
  right: max(12px, var(--fs-right));
  bottom: max(12px, var(--fs-bottom));
  z-index: 94;
  max-width: 520px;
  margin: 0 auto;
  border-radius: var(--radius-lg);
  background: rgba(28, 28, 30, 0.86);
  backdrop-filter: saturate(180%) blur(20px);
  -webkit-backdrop-filter: saturate(180%) blur(20px);
  padding: 8px;
  border: 1px solid rgba(255, 255, 255, 0.14);
}

@media (max-width: 560px) {
  .fs-device-tag {
    display: none;
  }
}
.vp-meta { flex-wrap: wrap; }
.vp-mini-btn[aria-pressed=true] { color: var(--accent-text); background: var(--accent-dim); }
.other-approval {
  color: var(--warn-text);
  background: var(--warn-dim);
  font-size: 13px;
  font-weight: 600;
  min-height: 40px;
  padding: 0 14px;
  border-bottom: 1px solid var(--separator);
}
.trace-msg { text-align: left; min-width: 0; color: inherit; font: inherit; }
.trace-msg.expanded { white-space: normal; overflow-wrap: anywhere; }
@media (max-width: 375px) {
  .vp-meta { gap: 4px; margin: 5px 10px; }
  .vp-mini-btn, .pad-toggle { padding: 0 8px; }
  .pad-toggle svg { display: none; }
}
.manage-list { color: var(--muted); font-size: 12px; line-height: 1.5; }
.phrase-edit { display: flex; gap: 8px; justify-content: space-between; align-items: center; margin-top: 6px; }
.phrase-edit input { min-width: 0; flex: 1; background: var(--surface); font-size: 16px; }
.phrase-edit button { flex: none; padding: 0 14px; min-height: 40px; background: var(--surface); }
.snippets .manage { color: var(--accent-text); background: var(--accent-dim); }
.extra-keys { grid-template-columns: repeat(4, minmax(0, 1fr)); }
.approval-title { overflow-wrap: anywhere; }
.approval-time { font-size: 12px; color: var(--warn-text); }
.approval-btns button { min-height: 42px; }
@media (pointer: coarse) and (max-height: 500px) {
  .viewport, .viewport.magnified { min-height: 0; height: max(150px, 57dvh); }
  .viewport:not(.magnified) .screen-frame-box,
  .viewport:not(.magnified) .screen-img { max-height: max(150px, 57dvh); }
}
</style>
