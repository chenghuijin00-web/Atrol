import assert from 'node:assert/strict'
import test from 'node:test'
import { PadGesture, offsetPointer } from '../web/src/utils/touchpad.ts'

const origin = { x: 0, y: 0 }

test('small jitter still taps, long holds and cancelled gestures do not', () => {
  const pad = new PadGesture()
  pad.down(1, origin, 0)
  assert.equal(pad.move(1, { x: 2, y: 1 }), undefined)
  assert.equal(pad.up(1, 100), 'click')
  pad.down(1, origin, 200)
  assert.equal(pad.up(1, 600), undefined)
  pad.down(1, origin, 700)
  assert.equal(pad.up(1, 750, true), undefined)
})

test('a swipe accumulates movement and never clicks on lift', () => {
  const pad = new PadGesture()
  pad.down(1, origin, 0)
  pad.move(1, { x: 2, y: 0 })
  assert.deepEqual(pad.move(1, { x: 5, y: 2 }), { action: 'move', x: 5, y: 2 })
  assert.deepEqual(pad.move(1, { x: 6, y: 2 }), { action: 'move', x: 1, y: 0 })
  assert.equal(pad.up(1, 100), undefined)
})

test('two fingers tap once or scroll without moving the cursor on lift', () => {
  const pad = new PadGesture()
  pad.down(1, origin, 0)
  pad.down(2, origin, 20)
  assert.equal(pad.up(1, 80), undefined)
  assert.equal(pad.up(2, 100), 'right_click')
  pad.down(1, origin, 200)
  pad.down(2, origin, 220)
  pad.move(1, { x: 0, y: -15 })
  assert.deepEqual(pad.move(2, { x: 0, y: -15 }), { action: 'scroll', dy: -1 })
  pad.up(2, 250)
  assert.equal(pad.move(1, origin), undefined)
  assert.equal(pad.up(1, 260), undefined)
})

test('pinching or cancelling either contact cannot trigger a right click', () => {
  for (const cancel of [true, false]) {
    const pad = new PadGesture()
    pad.down(1, origin, 0)
    pad.down(2, origin, 10)
    if (!cancel) {
      pad.move(1, { x: 6, y: 0 })
      pad.move(2, { x: -6, y: 0 })
    }
    pad.up(1, 60, cancel)
    assert.equal(pad.up(2, 70), undefined)
  }
})

test('movement is isotropic and constrained to the selected display', () => {
  for (const [w, h] of [[1920, 1080], [1080, 1920]]) {
    const p = offsetPointer(origin, 10, 10, w, h)
    assert.ok(Math.abs(p.x * w - p.y * h) < 0.001)
    assert.deepEqual(offsetPointer(p, 999, -999, w, h), { x: 1 - 1 / w, y: 0 })
  }
})

test('vertical pinch never leaks wheel ticks, even if one finger moves first', () => {
  const pad = new PadGesture()
  pad.down(1, { x: 80, y: 80 }, 0)
  pad.down(2, { x: 80, y: 120 }, 5)
  assert.equal(pad.move(1, { x: 80, y: 15 }), undefined)
  assert.equal(pad.move(2, { x: 80, y: 180 }), undefined)
  assert.equal(pad.up(1, 100), undefined)
  assert.equal(pad.up(2, 110), undefined)
})
