// Wire format: UTF-8 device ID + LF, big-endian display (4), desktop
// width/height (2 each), IDR flag (1), one Annex B access unit.
export function videoPacket(buffer: ArrayBuffer) {
  const bytes = new Uint8Array(buffer)
  const split = bytes.indexOf(10)
  if (split <= 0 || split + 10 >= bytes.length) return
  const header = new DataView(buffer, split + 1)
  return {
    device: new TextDecoder().decode(bytes.subarray(0, split)),
    display: header.getUint32(0),
    srcWidth: header.getUint16(4),
    srcHeight: header.getUint16(6),
    key: !!header.getUint8(8),
    data: bytes.subarray(split + 10),
  }
}

function avcCodec(data: Uint8Array) {
  for (let i = 3; i + 3 < data.length; i++) {
    if ((data[i] & 31) === 7 && data[i-1] === 1 && !data[i-2] && !data[i-3])
      return 'avc1.' + Array.from(data.subarray(i+1, i+4), b => b.toString(16).padStart(2, '0')).join('')
  }
  throw new Error('Missing AVC parameter set')
}

export class ScreenVideo {
  enabled = typeof VideoDecoder !== 'undefined' && typeof EncodedVideoChunk !== 'undefined'
  private decoder?: VideoDecoder
  private timer?: number
  private codec = ''
  constructor(private draw: (frame: VideoFrame) => Promise<void>, private fallback: () => void) {}

  close() {
    clearTimeout(this.timer)
    this.timer = undefined
    if (this.decoder && this.decoder.state !== 'closed') this.decoder.close()
    this.decoder = undefined
  }

  private fail = () => {
    this.close()
    this.enabled = false
    this.fallback()
  }

  push(key: boolean, data: Uint8Array) {
    if (!this.enabled) return
    try {
      if (key) {
        const codec = avcCodec(data)
        if (this.codec !== codec) this.close()
        this.codec = codec
      }
      if (!this.decoder) {
        if (!key) return
        const decoder = new VideoDecoder({
          output: frame => {
            if (decoder !== this.decoder) return frame.close()
            clearTimeout(this.timer)
            this.timer = undefined
            this.draw(frame).catch(() => {
              if (decoder === this.decoder) this.fail()
            }).finally(() => frame.close())
          },
          error: () => { if (decoder === this.decoder) this.fail() },
        })
        this.decoder = decoder
        decoder.configure({ codec: this.codec, optimizeForLatency: true })
      }
      if (this.decoder.decodeQueueSize > 8) return this.fail()
      this.timer ??= window.setTimeout(this.fail, 3000)
      this.decoder.decode(new EncodedVideoChunk({
        type: key ? 'key' : 'delta', timestamp: Math.round(performance.now() * 1000), data,
      }))
    } catch { this.fail() }
  }
}
