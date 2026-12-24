export type Point = { x: number; y: number }
export type PadAction = 'click' | 'double' | 'right_click'

// Keep one gesture alive until every finger has lifted, including after cancellation.
export class PadGesture {
  private fingers = new Map<number, { start: Point; last: Point }>()
  private count = 0
  private start = 0
  private moved = false
  private cancelled = false
  private delta = { x: 0, y: 0 }
  private scrollY = 0

  down(id: number, point: Point, time: number) {
    if (!this.fingers.size) {
      this.start = time
      this.count = 0
      this.moved = this.cancelled = false
    }
    this.fingers.set(id, { start: point, last: point })
    this.count++
    if (this.count > 2 || this.moved) this.cancelled = true
    this.delta = { x: 0, y: 0 }
    this.scrollY = 0
  }

  move(id: number, point: Point) {
    const finger = this.fingers.get(id)
    if (!finger || this.cancelled || this.fingers.size !== this.count) return
    const prev = finger.last
    finger.last = point
    this.delta.x += (point.x - prev.x) / this.count
    this.delta.y += (point.y - prev.y) / this.count
    const { x, y } = this.delta
    if (!this.moved && Math.hypot(point.x - finger.start.x, point.y - finger.start.y) < 4) return
    this.moved = true
    if (this.count === 1) {
      this.delta = { x: 0, y: 0 }
      return { action: 'move' as const, x, y }
    }
    // Count only travel shared by both contacts. A pinch can move one finger
    // far enough to generate a wheel tick before the other pointermove arrives.
    const [a, b] = [...this.fingers.values()]
    const ay = a.last.y - a.start.y
    const by = b.last.y - b.start.y
    if (ay * by < 0 && Math.min(Math.abs(ay), Math.abs(by)) > 4) this.cancelled = true
    if (ay * by <= 0 || this.cancelled) return
    const shared = Math.sign(ay) * Math.min(Math.abs(ay), Math.abs(by))
    const ticks = Math.trunc((shared - this.scrollY) / 14)
    if (!ticks) return
    this.scrollY += ticks * 14
    return { action: 'scroll' as const, dy: ticks }
  }

  up(id: number, time: number, cancelled = false): PadAction | undefined {
    if (!this.fingers.delete(id)) return
    this.cancelled ||= cancelled
    if (this.fingers.size || this.cancelled || this.moved || time - this.start > 300) return
    return this.count === 2 ? 'right_click' : 'click'
  }
}

export function offsetPointer(p: Point, dx: number, dy: number, width: number, height: number): Point {
  // Use equal physical distances on both axes, including portrait displays.
  const scale = Math.max(width, height) / 420
  return {
    x: Math.max(0, Math.min(1 - 1 / width, p.x + dx * scale / width)),
    y: Math.max(0, Math.min(1 - 1 / height, p.y + dy * scale / height)),
  }
}
