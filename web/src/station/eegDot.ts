// Точка калибровки ЭЭГ в задаче на внимание: траектория движения.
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
