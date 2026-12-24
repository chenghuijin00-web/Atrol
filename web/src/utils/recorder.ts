/**
 * 跨浏览器 16kHz 单声道 WAV 降噪录音器。
 *
 * 工程取舍（防物理串扰与多端兼容）：
 * 1. 显式开启 echoCancellation / noiseSuppression / autoGainControl，
 *    避免手机扬声器声或周边人声污染语音转写指令；
 * 2. 直接通过 Web Audio API 采样并本地编码为标准 16kHz 16-bit PCM WAV，
 *    天然兼容 iOS Safari、Android Chrome 与桌面浏览器，无需服务端额外依赖 FFmpeg。
 */

export class WavVoiceRecorder {
  private stream: MediaStream | null = null
  private ctx: AudioContext | null = null
  private source: MediaStreamAudioSourceNode | null = null
  private processor: ScriptProcessorNode | null = null
  private chunks: Float32Array[] = []
  private sampleRate = 48000
  private startedAt = 0

  async start(): Promise<void> {
    if (!navigator.mediaDevices?.getUserMedia) {
      throw new Error('当前浏览器或非 HTTPS 环境不支持麦克风录音，请改用 HTTPS/localhost 或文字输入')
    }
    this.chunks = []
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
    })
    const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext
    this.ctx = new AudioCtx()
    this.sampleRate = this.ctx.sampleRate
    this.source = this.ctx.createMediaStreamSource(this.stream)
    this.processor = this.ctx.createScriptProcessor(4096, 1, 1)
    this.processor.onaudioprocess = (ev) => {
      const input = ev.inputBuffer.getChannelData(0)
      this.chunks.push(new Float32Array(input))
    }
    this.source.connect(this.processor)
    this.processor.connect(this.ctx.destination)
    this.startedAt = Date.now()
  }

  async stop(): Promise<{ blob: Blob; durationMs: number }> {
    const durationMs = Date.now() - this.startedAt
    this.processor?.disconnect()
    this.source?.disconnect()
    this.stream?.getTracks().forEach((t) => t.stop())
    if (this.ctx) {
      await this.ctx.close().catch(() => {})
    }
    this.processor = null
    this.source = null
    this.stream = null
    this.ctx = null

    const merged = mergeFloat32(this.chunks)
    const downsampled = downsampleTo16k(merged, this.sampleRate)
    const wavBuffer = encodeWav16(downsampled, 16000)
    return {
      blob: new Blob([wavBuffer], { type: 'audio/wav' }),
      durationMs,
    }
  }
}

function mergeFloat32(list: Float32Array[]): Float32Array {
  const total = list.reduce((sum, a) => sum + a.length, 0)
  const out = new Float32Array(total)
  let offset = 0
  for (const arr of list) {
    out.set(arr, offset)
    offset += arr.length
  }
  return out
}

function downsampleTo16k(samples: Float32Array, srcRate: number): Float32Array {
  const targetRate = 16000
  if (srcRate <= targetRate || samples.length === 0) return samples
  const ratio = srcRate / targetRate
  const newLen = Math.max(1, Math.round(samples.length / ratio))
  const out = new Float32Array(newLen)
  let offsetOut = 0
  let offsetSrc = 0
  while (offsetOut < newLen) {
    const nextSrc = Math.min(samples.length, Math.round((offsetOut + 1) * ratio))
    let sum = 0
    let count = 0
    for (let i = offsetSrc; i < nextSrc; i++) {
      sum += samples[i]
      count++
    }
    out[offsetOut] = count > 0 ? sum / count : 0
    offsetOut++
    offsetSrc = nextSrc
  }
  return out
}

function encodeWav16(samples: Float32Array, sampleRate: number): ArrayBuffer {
  const buf = new ArrayBuffer(44 + samples.length * 2)
  const view = new DataView(buf)
  const writeStr = (offset: number, s: string) => {
    for (let i = 0; i < s.length; i++) view.setUint8(offset + i, s.charCodeAt(i))
  }
  writeStr(0, 'RIFF')
  view.setUint32(4, 36 + samples.length * 2, true)
  writeStr(8, 'WAVE')
  writeStr(12, 'fmt ')
  view.setUint32(16, 16, true)
  view.setUint16(20, 1, true)
  view.setUint16(22, 1, true)
  view.setUint32(24, sampleRate, true)
  view.setUint32(28, sampleRate * 2, true)
  view.setUint16(32, 2, true)
  view.setUint16(34, 16, true)
  writeStr(36, 'data')
  view.setUint32(40, samples.length * 2, true)
  let offset = 44
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]))
    view.setInt16(offset, s < 0 ? s * 0x8000 : s * 0x7fff, true)
    offset += 2
  }
  return buf
}
