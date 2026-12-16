/**
 * Звук калибровки ЭЭГ. Сигналы синтезируются здесь (Web Audio): файлов нет, интернет не нужен.
 * Участник с закрытыми глазами не видит экран: звук подтверждает точный момент начала блока.
 * Зрительная подсказка остаётся, звук её только дополняет. В игре звука нет.
 */

export type Cue = 'close' | 'open' | 'done' | 'tick'

export interface SoundSettings {
  enabled: boolean
  /** Громкость, процентов 0…100. */
  volume: number
  /** Тихие тики 3-2-1 на отсчёте перед блоком. */
  ticks: boolean
}

export const DEFAULT_SOUND: SoundSettings = { enabled: true, volume: 60, ticks: false }

/** Что видно из шага ЭЭГ для планировщика звука. */
export interface Beat {
  running: boolean
  /** Шаг закончен успешно. */
  done: boolean
  /** Номер блока 1…4, пока мост его не назвал: `null`. */
  segment: number | null
  phase: 'open' | 'closed' | null
  /** Секунд отсчёта перед блоком (целых, 3…1); вне отсчёта `null`. */
  prepLeft: number | null
}

/** Последняя секунда отсчёта, в которой слышны тики: 3, 2, 1. */
export const TICK_FROM = 3

/**
 * Какие сигналы играть при переходе `prev` -> `next`. Чистая функция: вызывается на каждое
 * событие от моста, поэтому звук привязан к фазе, а не к таймеру окна. Первое наблюдение
 * (`prev === null`) молчит: окно могло открыться посреди блока.
 */
export function cuesFor(prev: Beat | null, next: Beat, ticks: boolean): Cue[] {
  if (prev === null) return []
  const cues: Cue[] = []
  if (prev.running && next.done) cues.push('done')
  if (!next.running || next.phase === null) return cues
  if (next.prepLeft !== null) {
    const second = next.prepLeft
    if (ticks && second >= 1 && second <= TICK_FROM && second !== prev.prepLeft) cues.push('tick')
    return cues
  }
  const started = (prev.prepLeft !== null || prev.segment !== next.segment) && next.segment !== null
  if (started) cues.push(next.phase === 'closed' ? 'close' : 'open')
  return cues
}

export interface ToneSpec {
  /** Частота, Гц. */
  freq: number
  /** Начало от момента сигнала, с. */
  at: number
  /** Длительность, с. */
  length: number
  /** Пиковая громкость 0…1 до применения общей. */
  peak: number
}

/** Плавное начало, чтобы не было щелчка. */
export const ATTACK_S = 0.02
const NOTE = { c5: 523.25, e5: 659.25, g5: 783.99, b4: 493.88, e6: 1318.5, a5: 880 }

/** Мягкие короткие сигналы: «закройте» — два тона вниз, «откройте» — вверх, «готово» — аккорд. */
export function tonesFor(cue: Cue): ToneSpec[] {
  switch (cue) {
    case 'close':
      return [
        { freq: NOTE.e5, at: 0, length: 0.22, peak: 0.8 },
        { freq: NOTE.b4, at: 0.16, length: 0.4, peak: 0.8 },
      ]
    case 'open':
      return [
        { freq: NOTE.b4, at: 0, length: 0.22, peak: 0.8 },
        { freq: NOTE.e5, at: 0.16, length: 0.4, peak: 0.8 },
      ]
    case 'done':
      return [NOTE.c5, NOTE.e5, NOTE.g5].map((freq) => ({ freq, at: 0, length: 0.9, peak: 0.45 }))
    case 'tick':
      return [{ freq: NOTE.a5, at: 0, length: 0.07, peak: 0.25 }]
  }
}

/** Общий потолок: даже 100 % остаётся мягким. */
export const MASTER_GAIN = 0.35

export const gainOf = (volume: number): number =>
  (Math.min(100, Math.max(0, Number.isFinite(volume) ? volume : 0)) / 100) * MASTER_GAIN

/** То, что нужно от `AudioContext`; так проигрыватель проверяется без звуковой карты. */
export interface AudioParamLike {
  value: number
  setValueAtTime(value: number, time: number): unknown
  linearRampToValueAtTime(value: number, time: number): unknown
}
export interface AudioNodeLike {
  connect(target: unknown): unknown
}
export interface OscillatorLike extends AudioNodeLike {
  type: string
  frequency: AudioParamLike
  start(time: number): void
  stop(time: number): void
}
export interface GainLike extends AudioNodeLike {
  gain: AudioParamLike
}
export interface ContextLike {
  readonly currentTime: number
  readonly state: string
  readonly destination: unknown
  resume(): Promise<void>
  createOscillator(): OscillatorLike
  createGain(): GainLike
}

/** С такой задержкой от вызова ставится начало: чтобы планировщик успел принять узлы. */
export const LEAD_S = 0.005

export class CuePlayer {
  private context: ContextLike | null = null
  private readonly create: () => ContextLike

  constructor(create: () => ContextLike = defaultContext) {
    this.create = create
  }

  /** Открыть и разбудить контекст заранее (до первого сигнала), чтобы он не добавлял задержку. */
  prime(): void {
    const context = this.open()
    if (context !== null && context.state !== 'running') void context.resume().catch(() => undefined)
  }

  /** Играет сигнал; громкость 0 или нет звуковой системы: тихо, без ошибки. */
  play(cue: Cue, volume: number): void {
    const master = gainOf(volume)
    if (master <= 0) return
    const context = this.open()
    if (context === null) return
    if (context.state === 'running') this.schedule(context, cue, master)
    // после сна ПК или смены устройства вывода контекст может стоять: будим при каждом сигнале
    else void context.resume().then(() => this.schedule(context, cue, master), () => undefined)
  }

  private open(): ContextLike | null {
    if (this.context === null) {
      try {
        this.context = this.create()
      } catch {
        return null
      }
    }
    return this.context
  }

  private schedule(context: ContextLike, cue: Cue, master: number): void {
    const start = context.currentTime + LEAD_S
    for (const tone of tonesFor(cue)) {
      const osc = context.createOscillator()
      const gain = context.createGain()
      const begin = start + tone.at
      const end = begin + tone.length
      const peak = tone.peak * master
      osc.type = 'sine'
      osc.frequency.setValueAtTime(tone.freq, begin)
      gain.gain.setValueAtTime(0, begin)
      gain.gain.linearRampToValueAtTime(peak, begin + ATTACK_S)
      gain.gain.linearRampToValueAtTime(0, end)
      osc.connect(gain)
      gain.connect(context.destination)
      osc.start(begin)
      osc.stop(end + 0.02)
    }
  }
}

function defaultContext(): ContextLike {
  const Ctor = (globalThis as { AudioContext?: new (options?: object) => ContextLike }).AudioContext
  if (!Ctor) throw new Error('no Web Audio')
  return new Ctor({ latencyHint: 'interactive' })
}

/** Один проигрыватель на окно. */
export const cuePlayer = new CuePlayer()

/** Кнопка «Проверить звук»: «закройте», потом «откройте». */
export function playTest(volume: number, player: CuePlayer = cuePlayer, wait = 900): () => void {
  player.play('close', volume)
  const timer = setTimeout(() => player.play('open', volume), wait)
  return () => clearTimeout(timer)
}
