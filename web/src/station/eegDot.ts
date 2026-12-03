// Точка калибровки ЭЭГ в задаче на внимание: траектория и моменты, когда она становится кольцом.
// Чистые функции без React и DOM. Длины и скорости заданы в долях высоты окна.

/** Длительность блока и их число: `neurotlon_contracts.eeg_blocks` (сверяется тестом лаунчера). */
export const BLOCK_S = 15
export const BLOCKS_TOTAL = 4

/** Радиус круга вокруг центра, внутри которого движется точка. */
export const AREA_RADIUS = 0.15
/** Наибольшая скорость точки, высот окна в секунду. */
export const MAX_SPEED = 0.16
/** Частоты двух синусов по каждой оси, Гц: несоизмеримы, путь не повторяется за блок. */
export const MOTION_HZ = { x: [0.0831, 0.1733], y: [0.1307, 0.0971] } as const
const WEIGHTS = [0.65, 0.35] as const
/** Плавный старт из центра, с. */
const RAMP_S = 3

const wave = (hz: readonly [number, number], t: number): number =>
  WEIGHTS[0] * Math.sin(2 * Math.PI * hz[0] * t) + WEIGHTS[1] * Math.sin(2 * Math.PI * hz[1] * t)

const ease = (x: number): number => {
  const k = Math.min(1, Math.max(0, x))
  return k * k * (3 - 2 * k)
}

/** Смещение точки от центра через `t` секунд после начала задачи. */
export function dotPosition(t: number): { x: number; y: number } {
  if (t <= 0) return { x: 0, y: 0 }
  const x = wave(MOTION_HZ.x, t)
  const y = wave(MOTION_HZ.y, t)
  const scale = AREA_RADIUS * ease(t / RAMP_S)
  // квадрат [-1, 1] гладко переносится в круг: точка не выходит за радиус и не упирается в край
  return { x: scale * x * Math.sqrt(1 - (y * y) / 2), y: scale * y * Math.sqrt(1 - (x * x) / 2) }
}

export type DotVariant = 'moving' | 'still'

export interface Ring {
  /** Начало, с от начала блока. */
  at: number
  /** Длительность, с. */
  s: number
}

interface RingPlan {
  count: readonly [number, number]
  duration: readonly [number, number]
  /** Раньше этого времени колец нет, с. */
  from: number
  /** Наименьшая пауза между кольцами, с. */
  gap: number
}

const RING_PLANS: Record<DotVariant, RingPlan> = {
  moving: { count: [2, 3], duration: [0.5, 0.5], from: 3, gap: 3 },
  still: { count: [4, 6], duration: [0.3, 0.5], from: 1, gap: 1 },
}
/** Запас до конца блока, с. */
const TAIL_S = 0.5

/** Случайное расписание колец одного блока задачи. `random` — как `Math.random`. */
export function ringTimes(variant: DotVariant, random: () => number = Math.random): Ring[] {
  const plan = RING_PLANS[variant]
  const [low, high] = plan.count
  const count = Math.min(high, low + Math.floor(random() * (high - low + 1)))
  const durations = Array.from(
    { length: count },
    () => plan.duration[0] + random() * (plan.duration[1] - plan.duration[0]),
  )
  const busy = durations.reduce((sum, s) => sum + s, 0) + plan.gap * (count - 1)
  const free = Math.max(0, BLOCK_S - TAIL_S - plan.from - busy)
  // свободное время делится случайными отметками: порядок и паузы сохраняются
  const shifts = Array.from({ length: count }, () => random() * free).sort((a, b) => a - b)
  let before = plan.from
  return durations.map((s, i) => {
    const at = before + (shifts[i] as number)
    before += s + plan.gap
    return { at, s }
  })
}

export const isRing = (rings: readonly Ring[], t: number): boolean =>
  rings.some((ring) => t >= ring.at && t < ring.at + ring.s)
