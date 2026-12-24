const { chromium } = require(process.env.PLAYWRIGHT_CORE)
const assert = require('node:assert/strict')

async function run() {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_BIN })
  try {
    const page = await browser.newPage()
    page.setDefaultTimeout(5000)
    await page.goto(process.argv[2])
    await page.locator('.auth-input').first().fill('mobile')
    await page.locator('.auth-input').last().fill('Demo-pass-123')
    await page.locator('.auth-submit').click()
    await page.locator('.screen-img').waitFor()
    await page.locator('.access-pill').click()
    await page.getByText('访客分享', {exact:true}).click()
    for (const control of [false,true]) {
      if (control) await page.getByLabel('访客权限').selectOption('control')
      await page.getByText(control ? '生成键鼠控制链接' : '生成仅查看链接').click()
      const link = await page.getByLabel('访客链接').inputValue()
      assert.ok(link.startsWith('https://localhost:'))
      const guest = await browser.newPage({ignoreHTTPSErrors:true, viewport:{width:390,height:844},isMobile:true,hasTouch:true})
      guest.setDefaultTimeout(5500)
      await guest.goto(link)
      await guest.getByText('进入共享').click()
      await guest.locator('.picture img').waitFor()
      assert.ok(!guest.url().includes('#'))
      assert.equal(await guest.locator('form').count(),Number(control))
      assert.ok(await guest.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
      assert.ok(await guest.locator('.picture img').evaluate(img =>
        !img.dispatchEvent(new Event('gesturestart', { bubbles: true, cancelable: true }))))
      // 访客端双指缩放隔离与全屏播放验证
      const gCdp = await guest.context().newCDPSession(guest)
      const gPts = (type, touchPoints) => gCdp.send('Input.dispatchTouchEvent', { type, touchPoints })
      const sBox = await guest.locator('.stage').boundingBox()
      const sx = Math.round(sBox.x + sBox.width / 2)
      const sy = Math.round(sBox.y + sBox.height / 2)
      await gPts('touchStart', [{ x: sx - 26, y: sy, id: 1 }, { x: sx + 26, y: sy, id: 2 }])
      for (const d of [36, 52, 72]) await gPts('touchMove', [{ x: sx - d, y: sy, id: 1 }, { x: sx + d, y: sy, id: 2 }])
      await gPts('touchEnd', [])
      await guest.waitForTimeout(140)
      const gState = await guest.locator('.stage').evaluate(el => ({
        w: el.clientWidth,
        h: Math.round(el.getBoundingClientRect().height),
        imgW: el.querySelector('img').clientWidth,
        scale: visualViewport.scale,
        overflow: document.documentElement.scrollWidth - innerWidth,
      }))
      assert.equal(gState.scale, 1)
      assert.ok(gState.overflow <= 1, 'guest overflow after pinch: ' + gState.overflow)
      assert.ok(gState.imgW > gState.w * 1.4, 'guest pinch zoom: ' + JSON.stringify(gState))
      assert.ok(Math.abs(gState.h - Math.round(sBox.height)) <= 2, 'guest stage height shifted')
      await guest.getByRole('button', { name: '全屏播放', exact: true }).click()
      await guest.locator('.stage-wrap.is-fullscreen').waitFor()
      const gFs = await guest.locator('.stage-wrap.is-fullscreen').boundingBox()
      assert.ok(gFs && gFs.width >= 388 && gFs.height >= 840, 'guest fullscreen: ' + JSON.stringify(gFs))
      const portraitFrame = await guest.locator('.picture img').boundingBox()
      assert.ok(portraitFrame.width >= 388 && portraitFrame.height > 600, JSON.stringify(portraitFrame))
      await guest.setViewportSize({ width: 844, height: 390 })
      await guest.waitForSelector('.screen-plane:not(.rotated)')
      const landscapeFrame = await guest.locator('.picture img').boundingBox()
      assert.ok(landscapeFrame.width > 600 && landscapeFrame.height >= 388, JSON.stringify(landscapeFrame))
      await guest.getByRole('button', { name: '退出全屏', exact: true }).click()
      await guest.waitForFunction(() => !document.querySelector('.stage-wrap.is-fullscreen'))
      await guest.setViewportSize({ width: 390, height: 844 })
      if (control) {
        await guest.getByRole('button',{name:'弹幕',exact:true}).click()
      }
      await guest.getByLabel('弹幕内容').fill(control ? '控制端弹幕' : '仅查看弹幕')
      await guest.getByRole('button',{name:'发弹幕',exact:true}).click()
      await guest.getByText('弹幕已发送到对方屏幕右下角').waitFor()
      if (control) {
        await guest.getByLabel('远程输入文字').fill('访客输入')
        await guest.getByRole('button',{name:'输入',exact:true}).click()
        await guest.waitForTimeout(300)
      }
      await page.getByText('撤销',{exact:true}).click()
      await guest.getByText('重新连接').waitFor()
      assert.equal(await guest.locator('.picture img').count(),0)
      await guest.waitForTimeout(300)
      await guest.close()
    }
    await page.close()
    console.log('PASS desktop share panel and mobile guest over local HTTPS')
  } finally { await browser.close() }
}
run().catch(e=>{console.error(e.message.split('Call log')[0]);process.exitCode=1})
