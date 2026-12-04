// Модель экрана «Калибровка»: чистые функции и буфер сигналов. Без React и без DOM.
import { BLOCKS_TOTAL } from './eegDot.ts'
import * as t from './texts.ts'
import type { CalibrationPartView, CalibrationStage, CalibrationStepView, SensorView, StateView } from './types.ts'

export type CalibratingState = Extract<StateView, { kind: 'calibrating' }>

/** Окно графика, мс. */
export const WINDOW_MS = 10_000
/** Сколько мс после последнего кадра линия «едет» сама, пока не пришёл следующий (кадр раз в 100 мс). */
export const EXTRAPOLATE_MS = 250
/** Горизонтальные линии сетки шкалы 0…1. */
export const GRID = [0, 0.25, 0.5, 0.75, 1] as const
/** Порог долёта по умолчанию: сила `strike`, с которой бросок или удар долетает. Настраивается
 * на стенде; значение и границы: `ReachForce` в `shared/game-launch.schema.json` (сверяется тестом). */
export const DEFAULT_REACH_FORCE = 0.6
/** Варианты порога долёта на экране настройки, %: 35…90 с шагом 5. */
export const REACH_PERCENTS: readonly number[] = Array.from({ length: 12 }, (_, i) => 35 + i * 5)

const TRACK_ORDER = ['eeg', 'emg', 'emg_left', 'emg_right']

// ---------- шаги ----------

/** Шаг не держит калибровку: пройден или пропущен с разрешения волонтёра. */
export const isPassed = (step: CalibrationStepView): boolean =>
  step.status === 'done' || step.status === 'skipped'

/** Шаг, который сейчас на экране: по `current`, иначе идущий, иначе первый непройденный, иначе последний. */
export function activeStep(state: CalibratingState): CalibrationStepView | null {
  const { steps, current } = state
  if (steps.length === 0) return null
  const byCurrent =
    typeof current === 'number' ? steps[current] : steps.find((step) => step.id === current)
  if (byCurrent) return byCurrent
  return (
    steps.find((s) => s.status === 'running') ??
    steps.find((s) => !isPassed(s)) ??
    steps[steps.length - 1] ??
    null
  )
}

/** Понг узнаётся по общему шагу двух игроков; в футболе у каждого датчика свой шаг. */
export const isPong = (steps: readonly CalibrationStepView[]): boolean =>
  steps.some((s) => s.signals.length > 1)

const ID_ALIASES: Record<string, 'emg' | 'eeg'> = { muscle: 'emg', brain: 'eeg' }

/** Вид шага: `emg` или `eeg`; прежние `muscle`/`brain` понимаются как алиасы, иначе по сигналам. */
export function stepKind(step: CalibrationStepView): 'emg' | 'eeg' | null {
  const byId = ID_ALIASES[step.id] ?? (step.id === 'emg' || step.id === 'eeg' ? step.id : null)
  if (byId) return byId
  if (step.signals.includes('eeg')) return 'eeg'
  if (step.signals.some((s) => s.startsWith('emg'))) return 'emg'
  return null
}

/** Название карточки: готовое от ядра, иначе по виду шага. */
export function stepTitle(step: CalibrationStepView): string {
  const given = step.title?.trim()
  if (given) return given
  const kind = stepKind(step)
  if (kind) return t.CALIB.stepNames[kind] as string
  const [first] = step.signals
  return (first && t.CALIB.stepNames[first]) || first || step.id
}

/** Общая стадия: прежнее ядро её не шлёт, тогда по `ready` и шагам. */
export function calibrationStage(state: CalibratingState): CalibrationStage {
  if (state.stage) return state.stage
  if (state.ready) return 'review'
  return state.steps.length === 0 ? 'connecting' : 'running'
}

/** Целые секунды отсчёта перед шагом (не меньше 0); без числа — null. */
export function countdownDigit(state: CalibratingState): number | null {
  const n = activeStep(state)?.countdown_s ?? state.countdown_s
  return typeof n === 'number' && Number.isFinite(n) ? Math.max(0, Math.ceil(n)) : null
}

/** Подпись датчика для списка подключения: «Датчик ЭМГ». */
export const sensorName = (sensor: SensorView): string =>
  sensor.title?.trim()
    ? `${t.CALIB.sensorWord} ${sensor.title.trim()}`
    : (t.CALIB.sensorNames[sensor.signal] ?? trackLabel(sensor.signal))

/** Ключ состояния для подписи: `status` нового ядра, иначе `state`. */
const sensorKey = (sensor: SensorView): string => sensor.status ?? sensor.state

/** Подпись состояния датчика: «подключён», «подключаем», «не найден». */
export const sensorStateText = (sensor: SensorView): string =>
  t.CALIB.sensorState[sensorKey(sensor)] ?? sensorKey(sensor)

export const stepSubtitle = (step: CalibrationStepView): string => t.CALIB.stepSubtitles[step.step]

/** Что назвать в «Приготовьтесь»: «калибровка ЭЭГ: задача» или «Датчик 1 (влево)». */
export function countdownTitle(step: CalibrationStepView): string {
  const title = stepTitle(step)
  const [head, ...rest] = title.split(' ')
  return head === t.CALIB.titleHead ? t.CALIB.countdownCalibration(rest.join(' ')) : title
}

export type EegTask = 'attention' | 'count'

export const eegTask = (state: CalibratingState): EegTask => (state.eeg_task === 'count' ? 'count' : 'attention')

/** Объяснение перед шагом ЭЭГ. */
export const eegIntro = (state: CalibratingState): string => t.CALIB.eeg.intro[eegTask(state)]

export interface EegScene {
  /** Идёт отсчёт перед блоком. */
  prep: boolean
  /** Текст над точкой и под ней. */
  word: string
  hint: string
  /** Число, от которого считают: в строке над точкой после `word`, за ним `tail`. */
  countFrom: number | null
  tail: string
  /** Точка движется; иначе стоит в центре. */
  moving: boolean
}

/** Что в центре экрана прямо сейчас: по ходу шага от моста. */
export function eegScene(state: CalibratingState, step: CalibrationStepView): EegScene {
  const calm = { prep: false, countFrom: null, tail: '', moving: false }
  if (step.status !== 'running' || (step.phase !== 'rest' && step.phase !== 'task')) {
    return { ...calm, word: t.CALIB.getReady, hint: t.CALIB.readyHint }
  }
  const kind = eegTask(state)
  const task = step.phase === 'task'
  const texts = task ? t.CALIB.eeg.task[kind] : t.CALIB.eeg.rest
  const from = step.count_start ?? null
  const left = step.prep_left_s
  if (typeof left === 'number') {
    const now = t.CALIB.eeg.nowTask
    const what = !task ? t.CALIB.eeg.nowRest : kind === 'count' ? now.count(from) : now.attention
    return { ...calm, prep: true, word: t.CALIB.eeg.now(what, Math.max(1, Math.ceil(left))), hint: texts.hint }
  }
  if (task && kind === 'count' && from !== null) {
    const { lead, tail } = t.CALIB.eeg.countFrom
    return { ...calm, word: lead, countFrom: from, tail, hint: texts.hint }
  }
  return { ...calm, ...texts, moving: task && kind === 'attention' }
}

/** «Круг 2 из 4» на ЭЭГ; у старого ядра номера круга нет. */
export const roundNumber = (step: CalibrationStepView): string | null =>
  step.round && step.rounds_total ? t.CALIB.round(step.round, step.rounds_total) : null

/** «Круг 2 из 4 · Шаг 1 из 4» на ЭЭГ: круг и номер блока; пока мост блок не назвал — null. */
export function blockNumber(step: CalibrationStepView): string | null {
  if (step.status !== 'running' || !step.segment) return null
  const block = t.CALIB.blockNumber(step.segment, BLOCKS_TOTAL)
  const round = roundNumber(step)
  return round ? `${round} · ${block}` : block
}

export interface PauseText {
  title: string
  lead: string
}

const capital = (text: string): string => text.charAt(0).toUpperCase() + text.slice(1)

/** Что сказать на паузе между кругами. */
export function pauseText(state: CalibratingState, step: CalibrationStepView): PauseText {
  const task = eegTask(state)
  const { pause } = t.CALIB
  switch (step.pause) {
    case 'verify':
      return { title: pause.verify.title[task], lead: pause.verify.lead }
    case 'faster':
      return { title: pause.faster.title[task], lead: pause.faster.lead }
    case 'disturbed': {
      const reason = step.pause_reason?.trim()
      return { title: pause.disturbed.title, lead: reason ? `${capital(reason)}.` : pause.disturbed.lead }
    }
    default:
      return { title: pause.again.title[task], lead: pause.again.lead[task] }
  }
}

/** «Шаг 1 из 2 · ЭМГ»: где участник в калибровке. */
export function stepNumber(state: CalibratingState, step: CalibrationStepView): string {
  const title = stepTitle(step)
  const prefix = `${t.CALIB.titleHead} `
  const what = title.startsWith(prefix) ? title.slice(prefix.length) : title
  const index = state.steps.findIndex((s) => s.id === step.id)
  return t.CALIB.stepNumber(index + 1, state.steps.length, what)
}

/** Шаг, где участник смотрит на точку и не двигается. */
export const isEegStep = (step: CalibrationStepView): boolean => step.step === 'blocks'

export function statusText(step: CalibrationStepView): string {
  switch (step.status) {
    case 'pending':
      return t.CALIB.statusPending
    case 'running':
      return t.CALIB.statusRunning
    case 'done':
      return t.CALIB.statusDone
    case 'skipped':
      return t.CALIB.statusSkipped
    case 'failed':
      return step.reason_text?.trim() || t.CALIB.failedDefault
  }
}

export const clamp01 = (x: number): number => (Number.isFinite(x) ? Math.min(1, Math.max(0, x)) : 0)

/** Фаза цикла ЭМГ только у идущего шага: `countdown`/`waiting` — это не «напрягите/расслабьте». */
export function livePhase(step: CalibrationStepView): 'tense' | 'relax' | null {
  if (step.status !== 'running') return null
  return step.phase === 'tense' || step.phase === 'relax' ? step.phase : null
}

/** Подпись фазы цикла: что делать участнику прямо сейчас. */
export function phaseWord(step: CalibrationStepView): string {
  const phase = livePhase(step)
  if (phase === 'tense') return t.CALIB.tense
  if (phase === 'relax') return t.CALIB.relax
  return t.CALIB.getReady
}

export function phaseHint(step: CalibrationStepView): string {
  const phase = livePhase(step)
  if (phase === 'tense') return t.CALIB.tenseHint
  if (phase === 'relax') return t.CALIB.relaxHint
  return t.CALIB.readyHint
}

/** Целые секунды до конца фазы (с округлением вверх); без остатка от моста — null. */
export function secondsLeft(step: CalibrationStepView): number | null {
  if (step.status !== 'running') return null
  if (step.phase_left_s === null || !Number.isFinite(step.phase_left_s)) return null
  return Math.max(0, Math.ceil(step.phase_left_s))
}

export interface SegmentFill {
  /** Доля заполнения 0…1. */
  fill: number
  /** Цвет сегмента: расслабление или напряг (в цикле чередуются, первым идёт расслабление). */
  tone: 'tense' | 'relax'
  current: boolean
}

/** Полоса сегментов шага: заполнение считается по общему прогрессу, а не по номеру сегмента. */
export function segmentFills(step: CalibrationStepView): SegmentFill[] {
  const total = Math.max(1, Math.floor(step.segments_total) || 1)
  const done = step.status === 'done'
  const progress = done ? 1 : clamp01(step.progress)
  return Array.from({ length: total }, (_, i) => {
    const fill = clamp01(progress * total - i)
    return {
      fill,
      tone: i % 2 === 0 ? 'relax' : 'tense',
      current: step.status === 'running' && fill > 0 && fill < 1,
    }
  })
}

/** Дорожки графика: сигналы шагов в порядке ЭЭГ, ЭМГ, левая, правая, без повторов. */
export function trackSignals(steps: readonly CalibrationStepView[]): string[] {
  const all = new Set(steps.flatMap((s) => s.signals))
  const known = TRACK_ORDER.filter((name) => all.delete(name))
  return [...known, ...all]
}

/** Подписи дорожек дисциплины: в футболе датчики направлений, в понге игроки. */
export const trackNamesFor = (discipline: string): Record<string, string> =>
  discipline === 'football' ? { ...t.CALIB.trackNames, ...t.CALIB.footballTrackNames } : t.CALIB.trackNames

export const trackLabel = (signal: string, names: Record<string, string> = t.CALIB.trackNames): string =>
  names[signal] ?? signal

/** Подсказки проверки сигнала своей дисциплины. */
export function checkTips(discipline: string, state: CalibratingState): string[] {
  const tracks = trackSignals(state.steps)
  const tips: string[] = []
  if (isPong(state.steps)) tips.push(t.CALIB.tipPong)
  else if (discipline === 'football' && tracks.length > 1) tips.push(t.CALIB.tipFootball)
  else if (tracks.some((s) => s.startsWith('emg'))) tips.push(t.CALIB.tipEmg)
  if (tracks.includes('eeg')) {
    const passed = state.steps.some((s) => s.step === 'blocks' && s.status !== 'skipped')
    tips.push(passed && eegTask(state) === 'count' ? t.CALIB.tipEegCount : t.CALIB.tipEeg)
  }
  return tips
}

/** Долетит ли бросок или удар такой силы. */
export const strikeText = (force: number, reach: number = DEFAULT_REACH_FORCE): string =>
  force >= reach ? t.CALIB.strikeReaches : t.CALIB.strikeShort

export const forceText = (force: number): string => force.toFixed(2).replace('.', ',')

/** Шаг, который калибрует сигнал (для кнопок «Перекалибровать …»). */
export const stepFor = (
  steps: readonly CalibrationStepView[],
  match: (signal: string) => boolean,
): CalibrationStepView | undefined => steps.find((s) => s.signals.some(match))

export type SensorTone = 'good' | 'warn' | 'bad' | 'muted'

export function sensorTone(sensor: SensorView): SensorTone {
  switch (sensorKey(sensor)) {
    case 'connected':
    case 'ok':
    case 'live':
      return 'good'
    case 'connecting':
    case 'searching':
      return 'warn'
    case 'disconnected':
    case 'lost':
    case 'missing':
      return 'bad'
    default:
      return 'muted'
  }
}

/** «Датчик мышцы: подключён, 85 %» */
export function sensorText(sensor: SensorView): string {
  const name = sensorName(sensor)
  const state = sensorStateText(sensor)
  const battery =
    sensor.battery !== null && Number.isFinite(sensor.battery) ? `, ${Math.round(sensor.battery)} %` : ''
  return `${name}: ${state}${battery}`
}

// ---------- сигналы ----------

export interface Sample {
  t: number
  v: number
  ok: boolean
  r: string | null
}

export interface Burst {
  signal: string
  t: number
  rise: number
}

export interface Strike {
  signal: string
  t: number
  force: number
}

export interface SignalFrame {
  t: number
  signals: Record<string, { v: number; ok: boolean; r: string | null }>
  bursts: Burst[]
  strikes?: Strike[]
}

/** Текст причины недействительного значения по-русски; неизвестная причина — «нет данных». */
export function reasonText(reason: string | null | undefined): string {
  if (!reason) return t.REASON_UNKNOWN
  if (reason in t.REASONS) return t.REASONS[reason] as string
  const known = Object.values(t.REASONS)
  return known.includes(reason) ? reason : t.REASON_UNKNOWN
}

const isRecord = (x: unknown): x is Record<string, unknown> => typeof x === 'object' && x !== null && !Array.isArray(x)

function parseOne(raw: unknown): SignalFrame | null {
  if (!isRecord(raw) || typeof raw.t_ms !== 'number' || !Number.isFinite(raw.t_ms)) return null
  const signals: SignalFrame['signals'] = {}
  if (isRecord(raw.signals)) {
    for (const [name, value] of Object.entries(raw.signals)) {
      if (!isRecord(value) || typeof value.v !== 'number' || !Number.isFinite(value.v)) continue
      signals[name] = {
        v: clamp01(value.v),
        ok: value.ok !== false,
        r: typeof value.r === 'string' ? value.r : null,
      }
    }
  }
  const bursts: Burst[] = []
  if (Array.isArray(raw.bursts)) {
    for (const b of raw.bursts as unknown[]) {
      if (!isRecord(b) || typeof b.signal !== 'string' || typeof b.t_ms !== 'number') continue
      bursts.push({ signal: b.signal, t: b.t_ms, rise: typeof b.rise === 'number' ? b.rise : 0 })
    }
  }
  const strikes = parseStrikes(raw.strikes)
  return { t: raw.t_ms, signals, bursts, ...(strikes.length > 0 && { strikes }) }
}

function parseStrikes(raw: unknown): Strike[] {
  if (!Array.isArray(raw)) return []
  return (raw as unknown[]).flatMap((s) =>
    isRecord(s) && typeof s.signal === 'string' && typeof s.t_ms === 'number' && typeof s.force === 'number'
      ? [{ signal: s.signal, t: s.t_ms, force: clamp01(s.force) }]
      : [],
  )
}

export interface SignalBatch {
  /** Поколение моста: меняется при перезапуске или переподключении, шкала `t_ms` начинается заново. */
  gen: number | null
  frames: SignalFrame[]
}

/** Разбор кадра SSE `/api/signals`: `{gen, samples:[…], bursts}`; мусор отбрасывается. */
export function parseBatch(data: string): SignalBatch {
  let raw: unknown
  try {
    raw = JSON.parse(data)
  } catch {
    return { gen: null, frames: [] }
  }
  const gen = isRecord(raw) && typeof raw.gen === 'number' ? raw.gen : null
  return { gen, frames: parseFrames(raw) }
}

/** Кадры из уже разобранного JSON: `{samples:[…]}` или одиночный отсчёт. */
export function parseFrames(raw: unknown): SignalFrame[] {
  if (isRecord(raw) && Array.isArray(raw.samples)) {
    const bursts = parseOne({ t_ms: 0, bursts: raw.bursts })?.bursts ?? []
    const strikes = parseStrikes(raw.strikes)
    const frames = (raw.samples as unknown[]).flatMap((s) => parseOne(s) ?? [])
    const last = frames[frames.length - 1]
    if (last) {
      last.bursts = [...last.bursts, ...bursts]
      if (strikes.length > 0) last.strikes = [...(last.strikes ?? []), ...strikes]
    } else if (bursts.length > 0 || strikes.length > 0) {
      return [{ t: 0, signals: {}, bursts, ...(strikes.length > 0 && { strikes }) }]
    }
    return frames
  }
  const one = parseOne(raw)
  return one ? [one] : []
}

/** Кольцевой буфер фиксированной ёмкости: старые значения затираются новыми, без перевыделений. */
export class RingBuffer<T> {
  private readonly items: (T | undefined)[]
  private head = 0
  private count = 0
  readonly capacity: number

  constructor(capacity: number) {
    this.capacity = capacity
    this.items = new Array<T | undefined>(capacity)
  }

  get size(): number {
    return this.count
  }

  push(item: T): void {
    this.items[(this.head + this.count) % this.capacity] = item
    if (this.count < this.capacity) this.count += 1
    else this.head = (this.head + 1) % this.capacity
  }

  /** Содержимое от старого к новому. */
  toArray(): T[] {
    const out: T[] = []
    for (let i = 0; i < this.count; i += 1) out.push(this.items[(this.head + i) % this.capacity] as T)
    return out
  }

  clear(): void {
    this.head = 0
    this.count = 0
    this.items.fill(undefined)
  }
}

const SAMPLES_CAPACITY = 1500
const BURSTS_CAPACITY = 64
/** Если время кадра ушло назад дальше этого, мост перезапустился: прошлые значения не нужны. */
const REWIND_MS = 2000

/** Буферы сигналов вне состояния React: график читает их сам в каждом кадре отрисовки. */
export class SignalStore {
  private readonly samplesByName = new Map<string, RingBuffer<Sample>>()
  private readonly burstBuffer = new RingBuffer<Burst>(BURSTS_CAPACITY)
  private readonly strikeBuffer = new RingBuffer<Strike>(BURSTS_CAPACITY)
  /** Растёт с каждой новой силой и очисткой: по нему экран узнаёт, что подписи пора обновить. */
  strikeVersion = 0
  /** Поколение моста последнего кадра; null — кадров ещё не было. */
  gen: number | null = null
  /** Время последнего отсчёта моста, мс; null — данных ещё не было. */
  lastT: number | null = null
  /** Когда он пришёл (`performance.now()`), мс: для плавного движения между кадрами. */
  lastAt = 0

  /** Принимает кадр SSE: при смене поколения моста буфер очищается, шкала времени началась заново. */
  apply(batch: SignalBatch, now: number): void {
    if (batch.gen !== null) {
      if (this.gen !== null && batch.gen !== this.gen) this.clear()
      this.gen = batch.gen
    }
    for (const frame of batch.frames) this.push(frame, now)
  }

  push(frame: SignalFrame, now: number): void {
    // у кадра из одних событий нет своего времени отсчётов: «назад» по нему не считается
    const sampled = Object.keys(frame.signals).length > 0
    if (sampled && this.lastT !== null && frame.t < this.lastT - REWIND_MS) this.clear()
    for (const [name, value] of Object.entries(frame.signals)) {
      let buffer = this.samplesByName.get(name)
      if (!buffer) {
        buffer = new RingBuffer<Sample>(SAMPLES_CAPACITY)
        this.samplesByName.set(name, buffer)
      }
      buffer.push({ t: frame.t, v: value.v, ok: value.ok, r: value.r })
    }
    for (const burst of frame.bursts) this.burstBuffer.push(burst)
    for (const strike of frame.strikes ?? []) {
      this.strikeBuffer.push(strike)
      this.strikeVersion += 1
    }
    if (sampled && (this.lastT === null || frame.t >= this.lastT)) {
      this.lastT = frame.t
      this.lastAt = now
    }
  }

  samples(signal: string): Sample[] {
    return this.samplesByName.get(signal)?.toArray() ?? []
  }

  bursts(): Burst[] {
    return this.burstBuffer.toArray()
  }

  strikes(): Strike[] {
    return this.strikeBuffer.toArray()
  }

  /** Последняя сила по каждому сигналу. */
  lastStrikes(): Record<string, number> {
    return Object.fromEntries(this.strikes().map((s) => [s.signal, s.force]))
  }

  /** Правый край окна: время последнего отсчёта плюс время, прошедшее с его прихода (не больше предела). */
  windowEnd(now: number): number | null {
    if (this.lastT === null) return null
    return this.lastT + Math.min(Math.max(0, now - this.lastAt), EXTRAPOLATE_MS)
  }

  clear(): void {
    this.samplesByName.clear()
    this.burstBuffer.clear()
    this.strikeBuffer.clear()
    this.strikeVersion += 1
    this.gen = null
    this.lastT = null
    this.lastAt = 0
  }
}

export interface Segment {
  ok: boolean
  /** Причина для серых участков (по-русски), у действительных null. */
  reason: string | null
  /** Индексы первого и последнего отсчёта участка во входном массиве. */
  start: number
  end: number
}

/** Разбивка на подряд идущие участки с одним `valid`; серые делятся ещё и по причине. */
export function splitValid(samples: readonly Sample[]): Segment[] {
  const out: Segment[] = []
  samples.forEach((sample, i) => {
    const reason = sample.ok ? null : reasonText(sample.r)
    const last = out[out.length - 1]
    if (last && last.ok === sample.ok && last.reason === reason) last.end = i
    else out.push({ ok: sample.ok, reason, start: i, end: i })
  })
  return out
}

/** Отсчёты, попавшие в окно, плюс один перед ним (чтобы линия начиналась от левого края). */
export function inWindow(samples: readonly Sample[], end: number, windowMs = WINDOW_MS): Sample[] {
  const from = end - windowMs
  const first = samples.findIndex((s) => s.t >= from)
  if (first < 0) return []
  return samples.slice(Math.max(0, first - 1))
}

/** Положение времени на оси x: левая граница окна — `left`, правая — `left + width`. */
export function timeToX(time: number, end: number, left: number, width: number, windowMs = WINDOW_MS): number {
  return left + ((time - (end - windowMs)) / windowMs) * width
}

/** Положение значения 0…1 на оси y дорожки: 1 — верх, 0 — низ. */
export function valueToY(value: number, top: number, height: number): number {
  return top + (1 - clamp01(value)) * height
}

/** Метки `burst`, попавшие в окно, для сигнала. */
export function burstsFor<T extends { signal: string; t: number }>(
  bursts: readonly T[],
  signal: string,
  end: number,
  windowMs = WINDOW_MS,
): T[] {
  return bursts.filter((b) => b.signal === signal && b.t >= end - windowMs && b.t <= end)
}

/** Часть шага по сигналу; если ядро `parts` не прислало, берётся статус всего шага. */
export function partOf(step: CalibrationStepView, signal: string): CalibrationPartView {
  return (
    step.parts?.find((p) => p.signal === signal) ?? {
      signal,
      status: step.status,
      progress: step.progress,
      reason_text: step.reason_text,
    }
  )
}

/** Сигналы шага, чья часть не удалась (для «Повторить» по игроку). */
export const failedSignals = (step: CalibrationStepView): string[] =>
  step.signals.filter((s) => partOf(step, s).status === 'failed')
