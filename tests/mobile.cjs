const { chromium } = require(process.env.PLAYWRIGHT_CORE || 'playwright-core')
const assert = require('node:assert/strict')
const path = require('node:path')

async function run() {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_BIN || undefined })
  try {
    const page = await browser.newPage({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true })
    const errors = []
    page.on('pageerror', e => errors.push(e.message))
    page.setDefaultTimeout(5000)
    const button = name => page.getByRole('button', {name, exact:true})
    const check = async name => {
      await page.waitForTimeout(200)
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)
      assert.ok(overflow <= 1, name + ' overflow ' + overflow)
      if (process.env.FFR_SCREENSHOTS) await page.screenshot({path:path.join(process.env.FFR_SCREENSHOTS,name+'.png'),fullPage:name !== 'landscape'})
    }
    await page.addInitScript(() => {
      const Native = window.WebSocket
      window.WebSocket = class extends Native {
        constructor(...args) {
          super(...args)
          window.testConnection = this
          window.pointerPackets = []
        }
        send(raw) {
          const packet = JSON.parse(raw)
          if (packet.type === 'input.mouse') window.pointerPackets.push(packet)
          super.send(raw)
        }
      }
    })
    await page.goto(process.argv[2])
    await page.locator('.auth-input').first().fill('mobile')
    await page.locator('.auth-input').last().fill('Demo-pass-123')
    await page.locator('.auth-submit').click()
    await button('T3 Code').waitFor()
    if (process.env.TEST_VIDEO) {
      await page.waitForFunction(() => {
        const canvas = document.querySelector('canvas.screen-img')
        return canvas?.width === 1280 && canvas.getContext('2d').getImageData(10, 10, 1, 1).data[2] > 200
      })
    }
    await check('mobile')
    const cdp = await page.context().newCDPSession(page)
    const points = (type, touchPoints) => cdp.send('Input.dispatchTouchEvent', { type, touchPoints })
    const pinch = async () => {
      const box = await page.locator('.viewport').boundingBox()
      const x = Math.round(box.x + box.width / 2)
      const y = Math.round(box.y + box.height / 2)
      const pair = d => [{ x: x-d, y, id: 1 }, { x: x+d, y, id: 2 }]
      await points('touchStart', pair(28))
      for (const d of [36, 50, 75, 100]) await points('touchMove', pair(d))
      await points('touchEnd', [])
      await page.waitForTimeout(150)
      assert.equal(await page.evaluate(() => visualViewport.scale), 1)
      assert.equal(await page.evaluate(() => window.pointerPackets.length), 0)
    }
    const inline = await page.locator('.screen-img').boundingBox()
    const trigger = await button('全屏播放').boundingBox()
    assert.ok(Math.abs(inline.x + inline.width - trigger.x - trigger.width - 6) < 2, JSON.stringify({inline,trigger}))
    assert.ok(Math.abs(inline.y + inline.height - trigger.y - trigger.height - 6) < 2)
    await pinch()
    assert.ok(await page.locator('.screen-img').evaluate(img =>
      !img.dispatchEvent(new Event('gesturestart', { bubbles: true, cancelable: true }))))
    // 验证双指放大与双指拖放：画面放大且视口高度与网页布局不变、无横溢
    const zoomedSize = await page.locator('.viewport').evaluate(el => ({
      w: el.clientWidth,
      h: Math.round(el.getBoundingClientRect().height),
      imgW: el.querySelector('.screen-img').clientWidth,
      sl: el.scrollLeft,
    }))
    assert.ok(zoomedSize.imgW > zoomedSize.w * 1.5, 'pinch should zoom image: ' + JSON.stringify(zoomedSize))
    // 双指平移拖动：仅移动画面内部滚动，不触发网页缩放或远程点击
    {
      const b = await page.locator('.viewport').boundingBox()
      const cx = Math.round(b.x + b.width / 2)
      const cy = Math.round(b.y + b.height / 2)
      await points('touchStart', [{ x: cx - 35, y: cy, id: 1 }, { x: cx + 35, y: cy, id: 2 }])
      for (const dx of [15, 35, 55]) {
        await points('touchMove', [{ x: cx - 35 - dx, y: cy, id: 1 }, { x: cx + 35 - dx, y: cy, id: 2 }])
      }
      await points('touchEnd', [])
      await page.waitForTimeout(120)
      const afterPan = await page.locator('.viewport').evaluate(el => ({
        h: Math.round(el.getBoundingClientRect().height),
        sl: el.scrollLeft,
        overflow: document.documentElement.scrollWidth - innerWidth,
        scale: visualViewport.scale,
      }))
      assert.equal(afterPan.scale, 1)
      assert.ok(afterPan.overflow <= 1, 'overflow after two-finger pan: ' + afterPan.overflow)
      assert.ok(Math.abs(afterPan.h - zoomedSize.h) <= 2, 'height shifted during zoom/pan')
      assert.ok(afterPan.sl > zoomedSize.sl + 10, 'two-finger drag should pan zoomed screen: ' + JSON.stringify({ before: zoomedSize.sl, after: afterPan.sl }))
      assert.equal(await page.evaluate(() => window.pointerPackets.length), 0)
    }
    await button('切换画面放大倍数').tap()
    await pinch()
    const box = await page.locator('.viewport').boundingBox()
    const x = Math.round(box.x + box.width / 2)
    const y = Math.round(box.y + box.height / 2)
    await points('touchStart', [{x, y}])
    for (const dx of [10, 25, 50, 70]) {
      await points('touchMove', [{x:x-dx, y}])
      await page.waitForTimeout(40)
    }
    await points('touchEnd', [])
    await page.waitForTimeout(500)
    assert.equal(await page.evaluate(() => window.pointerPackets.length), 0)
    const rect = await page.locator('.screen-img').boundingBox()
    assert.ok(rect.x < box.x - 10)
    await page.touchscreen.tap(x,y)
    const packets = await page.evaluate(() => window.pointerPackets)
    assert.equal(packets.length, 1)
    assert.ok(Math.abs(packets[0].x - (x-rect.x)/rect.width) < .01)
    await button('切换画面放大倍数').tap()
    await button('切换画面放大倍数').tap()
    assert.equal(await page.evaluate(() => visualViewport.scale), 1)
    // 验证手机端全屏播放与退出全屏
    const visible = await page.locator('.viewport').boundingBox()
    const zoomTrigger = await button('全屏播放').boundingBox()
    assert.ok(Math.abs(visible.x + visible.width - zoomTrigger.x - zoomTrigger.width - 6) < 2, JSON.stringify({visible,zoomTrigger}))
    assert.ok(Math.abs(visible.y + visible.height - zoomTrigger.y - zoomTrigger.height - 6) < 2)
    // 模拟没有原生全屏的内置浏览器
    await page.evaluate(() => { HTMLElement.prototype.requestFullscreen = undefined })
    await button('全屏播放').tap()
    await page.locator('.viewport-wrap.is-fullscreen').waitFor()
    const fsBox = await page.locator('.viewport-wrap.is-fullscreen').boundingBox()
    assert.ok(fsBox && fsBox.width >= 388 && fsBox.height >= 840, 'mobile fullscreen box: ' + JSON.stringify(fsBox))
    await check('mobile-fullscreen')
    assert.equal(await page.evaluate(() => window.pointerPackets.length), 1)
    const rotated = await page.locator('.screen-img').boundingBox()
    assert.ok(rotated.width >= 388 && Math.abs(rotated.height / rotated.width - 1.6) < .01, JSON.stringify(rotated))
    await page.touchscreen.tap(rotated.x + rotated.width * .37, rotated.y + rotated.height * .25)
    const remote = await page.evaluate(() => window.pointerPackets.at(-1))
    assert.ok(Math.abs(remote.x - .25) < .01 && Math.abs(remote.y - .63) < .01, JSON.stringify(remote))
    await page.setViewportSize({ width: 844, height: 390 })
    await page.waitForSelector('.screen-plane:not(.rotated)')
    const wide = await page.locator('.screen-img').boundingBox()
    assert.ok(wide.height >= 388 && Math.abs(wide.width / wide.height - 1.6) < .01, JSON.stringify(wide))
    await page.touchscreen.tap(wide.x + wide.width * .33, wide.y + wide.height * .58)
    const landscape = await page.evaluate(() => window.pointerPackets.at(-1))
    assert.ok(Math.abs(landscape.x - .33) < .01 && Math.abs(landscape.y - .58) < .01, JSON.stringify(landscape))
    await button('退出全屏').click()
    await page.waitForFunction(() => !document.querySelector('.viewport-wrap.is-fullscreen'))
    await page.setViewportSize({width: 932, height: 430})
    await check('landscape')
    assert.ok(await page.locator('.mobile-nav').isVisible())
    await page.setViewportSize({width:390,height:844})
    await page.locator('[aria-label=操作指令]').focus()
    assert.ok(await page.locator('[aria-label=操作指令]').evaluate(el => parseFloat(getComputedStyle(el).fontSize) >= 16))
    await page.locator('[aria-label=操作指令]').blur()
    await page.locator('.disp-pill').click()
    await page.locator('.screen-img').waitFor()
    assert.match(await page.locator('.disp-pill').textContent(), /副屏 2/)
    await page.locator('.disp-pill').click()
    await button('T3 Code').waitFor()
    assert.match(await page.locator('.disp-pill').textContent(), /主屏/)
    await page.evaluate(() => window.testConnection.close())
    await page.waitForFunction(() => !document.querySelector('.screen-img'))
    await button('T3 Code').waitFor({timeout:10000})
    for (const factor of [2, 3, 1]) {
      await button('切换画面放大倍数').click()
      const sizes = await page.locator('.viewport').evaluate(el => [el.clientWidth, el.querySelector('.screen-img').clientWidth])
      assert.ok(Math.abs(sizes[0]*factor - sizes[1]) < 3, JSON.stringify(sizes))
    }
    await page.locator('[aria-label=操作指令]').fill('打开ChatGPT')
    await button('执行').click()
    await page.getByText('已切到 ChatGPT').waitFor()
    assert.match(await page.locator('.rail button').nth(2).textContent(), /ChatGPT.*关闭/)
    await page.waitForTimeout(600)
    await page.locator('.rail .closing').click()
    await page.waitForTimeout(600)
    await button('T3 Code').click()
    await page.getByText('已切到 T3 Code').waitFor()
    await button('应用').click()
    await button('调整顺序').click()
    await button('上移 ChatGPT').click()
    assert.equal(await button('手动排序').getAttribute('aria-pressed'),'true')
    await button('最近优先').click()
    await button('Claude').click()
    await button('手动排序').click()
    await button('上移 Claude').click()
    await button('上移 Claude').click()
    await button('完成').click()
    await check('shelf')
    await button('收起').click()
    assert.match(await page.locator('.rail button').nth(2).textContent(), /Claude/)
    await button('发指令').click()
    await button('查进度').click()
    await check('write')
    await button('常用语').click()
    await page.locator('[aria-label=常用语名称]').fill('测试短语')
    await page.locator('.phrase-edit button').first().click()
    await button('测试短语').waitFor()
    await button('仅输入').click()
    // No microphone or audio data. Hold the mock transcription open across a device change.
    await page.evaluate(() => {
      navigator.mediaDevices.getUserMedia = async () => ({getTracks: () => []})
      window.AudioContext = class {
        sampleRate = 48000
        createMediaStreamSource() { return { connect() {}, disconnect() {} } }
        createScriptProcessor() { return { connect() {}, disconnect() {} } }
        async close() {}
      }
    })
    let resolveRoute
    const transcription = new Promise(resolve => { resolveRoute = resolve })
    await page.route('**/api/voice/transcribe', route => { resolveRoute(route) })
    await button('语音预览').click()
    await button('开始语音输入').click()
    await button('结束录音并转写').waitFor()
    await page.waitForTimeout(420)
    await button('结束录音并转写').click()
    const pending = await Promise.race([transcription, page.waitForTimeout(3000).then(() => null)])
    assert.ok(pending)
    await page.locator('[aria-label=操作指令]').fill('不要发送到其他电脑')
    await page.locator('.dynamic-pill').click()
    await page.locator('.switcher button').filter({hasText:'家里'}).click()
    await button('Trae CN').click()
    await pending.fulfill({json:{text:'上一台电脑的迟到转写',latency_ms:500}})
    await page.waitForTimeout(200)
    assert.equal(await page.locator('[aria-label=操作指令]').inputValue(), '')
    assert.equal(await button('Claude').count(), 0)
    await button('发指令').click()
    assert.equal(await button('测试短语').count(), 0)
    await button('发指令').click()
    await page.reload()
    await button('Trae CN').waitFor()
    await button('设备').click()
    await button('配对电脑').click()
    await page.locator('.pair-code').waitFor()
    assert.equal(await page.locator('.address').textContent(), process.argv[2])
    await button('同一局域网').click()
    assert.ok((await page.locator('.pair-cmd code').textContent()).includes(await page.locator('.address').textContent()))
    await button('收起').click()
    await button('控屏').click()
    await page.setViewportSize({width:320,height:640})
    await check('narrow')
    await page.locator('.dynamic-pill').click()
    await page.locator('.switcher button').filter({hasText:'工作室'}).click()
    await button('T3 Code').waitFor()
    assert.match(await page.locator('.rail button').nth(2).textContent(), /Claude/)
    await button('发指令').click()
    await button('测试短语').click()
    assert.match(await page.locator('textarea').inputValue(), /汇报/)
    await button('发指令').click()
    await button('更多键').click()
    await button('换行').waitFor()
    await button('收起').click()
    await page.locator('[aria-label=操作指令]').fill('模拟等待审批')
    await button('执行').click()
    await button('允许执行').waitFor()
    await check('approval')
    await page.locator('.dynamic-pill').click()
    await page.locator('.switcher button').filter({hasText:'家里'}).click()
    await page.locator('.other-approval').waitFor()
    assert.equal(await button('允许执行').count(),0)
    await page.locator('.other-approval').click()
    await button('拒绝').click()
    await button('执行').waitFor()
    await page.locator('[aria-label=操作指令]').fill('模拟急停')
    await button('执行').click()
    await button('急停 工作室主机').waitFor()
    await page.locator('[aria-label=操作指令]').fill('尚未发送的草稿')
    await button('设备').click()
    await button('急停 工作室主机').click()
    await button('控屏').click()
    await button('执行').waitFor()
    assert.equal(await page.locator('[aria-label=操作指令]').inputValue(),'尚未发送的草稿')
    await page.locator('.header-icon-btn').last().click()
    await page.setViewportSize({width:1366,height:900})
    await check('desktop')
    assert.deepEqual(errors, [])
    await page.context().clearCookies()
    await page.evaluate(() => window.testConnection.close())
    await page.locator('.auth-submit').waitFor()
    assert.equal(await page.evaluate(() => localStorage.getItem('ffr_token_v1')), null)
    await page.locator('.auth-input').first().fill('mobile')
    await page.locator('.auth-input').last().fill('Demo-pass-123')
    await page.locator('.auth-submit').click()
    await button('T3 Code').waitFor()
    await page.locator('.logout-btn').click()
    await page.locator('.auth-submit').waitFor()
    await page.close()
  } finally { await browser.close() }
}
run().catch(e => {console.error(e);process.exitCode=1})
