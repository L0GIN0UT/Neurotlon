// Точка калибровки ЭЭГ в задаче на внимание: траектория движения.
// Чистые функции без React и DOM. Длины и скорости заданы в долях высоты окна.

/** Длительность блока и их число: `neurotlon_contracts.eeg_blocks` (сверяется тестом лаунчера). */
export const BLOCK_S = 15
export const BLOCKS_TOTAL = 4

export const DOT_SPEEDS = ['calm', 'fast', 'very_fast'] as const
/** Настройка стенда «Начальная скорость точки»: те же значения в `config.py` лаунчера (сверяется его тестом). */
export type DotSpeed = (typeof DOT_SPEEDS)[number]
export const DEFAULT_DOT_SPEED: DotSpeed = 'very_fast'
/** Потолок скорости точки на кругах калибровки: `DOT_SPEED_MAX` в `neurotlon_contracts`. */
export const DOT_SPEED_MAX = 0.96

/** Наибольший радиус круга движения: дальше точка наезжает на тексты. Под него размечен экран. */
export const MAX_AREA_RADIUS = 0.18

export interface DotMotion {
  /** Радиус круга вокруг центра, внутри которого движется точка. */
  radius: number
  /** Предел скорости точки, высот окна в секунду. */
  maxSpeed: number
  /** Во сколько раз частоты траектории выше исходных: чем выше, тем чаще смены направления. */
  rate: number
  /** Плавный старт из центра, с. */
  rampS: number
}

export const DOT_MOTIONS: Record<DotSpeed, DotMotion> = {
  calm: { radius: 0.15, maxSpeed: 0.16, rate: 1, rampS: 3 },
  fast: { radius: MAX_AREA_RADIUS, maxSpeed: 0.32, rate: 1.7, rampS: 1 },
  very_fast: { radius: MAX_AREA_RADIUS, maxSpeed: 0.48, rate: 2.55, rampS: 1 },
}

/** Значение из снимка ядра; незнакомое или отсутствующее: скорость по умолчанию. */
export const dotMotion = (value: string | undefined): DotSpeed =>
  DOT_SPEEDS.find((speed) => speed === value) ?? DEFAULT_DOT_SPEED

/** Движение с пределом скорости `speed`: круг и плавный старт ближайшей настройки не медленнее
 * (выше «очень быстрой» её же), частоты траектории растут вместе с пределом. */
export function motionAt(speed: number): DotMotion {
  const limit = Math.min(DOT_SPEED_MAX, Math.max(DOT_MOTIONS.calm.maxSpeed, speed))
  const near = DOT_SPEEDS.map((name) => DOT_MOTIONS[name]).find((m) => m.maxSpeed >= limit) ?? DOT_MOTIONS.very_fast
  const scale = limit / near.maxSpeed
  // медленнее настройки и выход из центра дольше: иначе на старте точка обгонит предел
  return { ...near, maxSpeed: limit, rate: near.rate * scale, rampS: near.rampS * Math.max(1, 1 / scale) }
}

/** Скорость точки: название настройки или предел скорости числом от ядра. */
export type DotPace = DotSpeed | number

const motionOf = (pace: DotPace): DotMotion => (typeof pace === 'number' ? motionAt(pace) : DOT_MOTIONS[pace])

/** Исходные частоты двух синусов по каждой оси, Гц: несоизмеримы, путь не повторяется за блок. */
const BASE_HZ = { x: [0.0831, 0.1733], y: [0.1307, 0.0971] } as const
const WEIGHTS = [0.65, 0.35] as const

const wave = (hz: readonly [number, number], t: number): number =>
  WEIGHTS[0] * Math.sin(2 * Math.PI * hz[0] * t) + WEIGHTS[1] * Math.sin(2 * Math.PI * hz[1] * t)

const ease = (x: number): number => {
  const k = Math.min(1, Math.max(0, x))
  return k * k * (3 - 2 * k)
}

/** За сколько секунд точка после блока задачи приезжает в центр: во время отсчёта перед
 * следующим блоком, до записываемой части. */
export const RETURN_S = 0.9

/** Смещение точки через `t` секунд после конца задачи: по прямой из `from` в центр, с плавными
 * разгоном и торможением. */
export function returnPosition(from: { x: number; y: number }, t: number): { x: number; y: number } {
  const left = 1 - ease(t / RETURN_S)
  return left > 0 ? { x: from.x * left, y: from.y * left } : { x: 0, y: 0 }
}

/** Смещение точки от центра через `t` секунд после начала задачи. */
export function dotPosition(t: number, pace: DotPace = DEFAULT_DOT_SPEED): { x: number; y: number } {
  if (t <= 0) return { x: 0, y: 0 }
  const { radius, rate, rampS } = motionOf(pace)
  const x = wave(BASE_HZ.x, t * rate)
  const y = wave(BASE_HZ.y, t * rate)
  const scale = radius * ease(t / rampS)
  // квадрат [-1, 1] гладко переносится в круг: точка не выходит за радиус и не упирается в край
  return { x: scale * x * Math.sqrt(1 - (y * y) / 2), y: scale * y * Math.sqrt(1 - (x * x) / 2) }
}
