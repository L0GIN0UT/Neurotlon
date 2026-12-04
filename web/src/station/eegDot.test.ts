import { describe, expect, it } from 'vitest'
import {
  BLOCK_S,
  BLOCKS_TOTAL,
  DEFAULT_DOT_SPEED,
  DOT_MOTIONS,
  DOT_SPEED_MAX,
  DOT_SPEEDS,
  dotMotion,
  dotPosition,
  MAX_AREA_RADIUS,
  motionAt,
  RETURN_S,
  returnPosition,
} from './eegDot.ts'
import type { DotPace, DotSpeed } from './eegDot.ts'

const STEP = 0.005
const times = (seconds: number) => Array.from({ length: Math.round(seconds / STEP) + 1 }, (_, i) => i * STEP)

function measure(speed: DotPace, seconds: number) {
  let previous = dotPosition(0, speed)
  let max = 0
  let path = 0
  let reach = 0
  let turn = 0
  let velocity = { x: 0, y: 0 }
  let reversals = 0
  for (const t of times(seconds).slice(1)) {
    const next = dotPosition(t, speed)
    const v = { x: (next.x - previous.x) / STEP, y: (next.y - previous.y) / STEP }
    max = Math.max(max, Math.hypot(v.x, v.y))
    path += Math.hypot(next.x - previous.x, next.y - previous.y)
    reach = Math.max(reach, Math.hypot(next.x, next.y))
    turn = Math.max(turn, Math.hypot(v.x - velocity.x, v.y - velocity.y) / STEP)
    reversals += Number(v.x * velocity.x < 0) + Number(v.y * velocity.y < 0)
    velocity = v
    previous = next
  }
  return { max, mean: path / seconds, reach, turn, reversals }
}

const LIMITS: Record<DotSpeed, { radius: number; max: number; ramp: number }> = {
  calm: { radius: 0.15, max: 0.16, ramp: 3 },
  fast: { radius: 0.18, max: 0.32, ramp: 1 },
  very_fast: { radius: 0.18, max: 0.48, ramp: 1 },
}

describe('moving dot trajectory', () => {
  it('offers three speeds, the fastest by default and for unknown values', () => {
    expect(DOT_SPEEDS).toEqual(['calm', 'fast', 'very_fast'])
    expect(DEFAULT_DOT_SPEED).toBe('very_fast')
    expect(dotMotion(undefined)).toBe('very_fast')
    expect(dotMotion('warp')).toBe('very_fast')
    expect(dotMotion('calm')).toBe('calm')
    expect(dotPosition(7)).toEqual(dotPosition(7, 'very_fast'))
  })

  it.each(DOT_SPEEDS)('%s given as a number is the same motion', (speed) => {
    expect(motionAt(DOT_MOTIONS[speed].maxSpeed)).toEqual(DOT_MOTIONS[speed])
    expect(dotPosition(9.3, DOT_MOTIONS[speed].maxSpeed)).toEqual(dotPosition(9.3, speed))
  })

  // скорости лестницы кругов: 0.48 x 1.10, x 1.35, x 1.70 и потолок
  it.each([0.216, 0.4, 0.528, 0.648, 0.816, 0.8976, 0.96])('keeps %s inside the circle, smooth and within the limit', (limit) => {
    const seen = measure(limit, 600)
    expect(seen.reach).toBeLessThanOrEqual(motionAt(limit).radius)
    expect(motionAt(limit).radius).toBeLessThanOrEqual(0.2)
    expect(seen.max).toBeLessThanOrEqual(limit)
    expect(seen.max).toBeGreaterThan(limit * 0.9)
    expect(seen.turn).toBeLessThan(6) // высот окна на с²: путь без рывков и на потолке
    expect(dotPosition(0, limit)).toEqual({ x: 0, y: 0 })
    const first = dotPosition(0.05, limit)
    expect(Math.hypot(first.x, first.y) / 0.05).toBeLessThan(0.03)
  })

  it('never passes the ceiling and never gets slower than the calm dot', () => {
    expect(DOT_SPEED_MAX).toBe(2 * DOT_MOTIONS.very_fast.maxSpeed)
    expect(motionAt(5).maxSpeed).toBe(DOT_SPEED_MAX)
    expect(motionAt(0)).toEqual(DOT_MOTIONS.calm)
  })

  it.each(DOT_SPEEDS)('%s starts in the centre and eases out of it', (speed) => {
    expect(dotPosition(0, speed)).toEqual({ x: 0, y: 0 })
    expect(dotPosition(-1, speed)).toEqual({ x: 0, y: 0 })
    const first = dotPosition(0.05, speed)
    expect(Math.hypot(first.x, first.y) / 0.05).toBeLessThan(0.02)
    expect(DOT_MOTIONS[speed].rampS).toBe(LIMITS[speed].ramp)
  })

  it.each(DOT_SPEEDS)('%s stays inside its circle and below its speed limit', (speed) => {
    const { radius, max } = LIMITS[speed]
    expect([DOT_MOTIONS[speed].radius, DOT_MOTIONS[speed].maxSpeed]).toEqual([radius, max])
    expect(radius).toBeLessThanOrEqual(MAX_AREA_RADIUS)
    expect(MAX_AREA_RADIUS).toBeLessThanOrEqual(0.2)
    const seen = measure(speed, 600)
    expect(seen.reach).toBeLessThanOrEqual(radius)
    expect(seen.reach).toBeGreaterThan(radius * 0.9)
    expect(seen.max).toBeLessThanOrEqual(max)
    expect(seen.max).toBeGreaterThan(max * 0.9)
  })

  // непрерывность: за шаг точка проходит не больше предела скорости, а скорость меняется плавно
  it.each(DOT_SPEEDS)('%s has no jumps in the position or in the velocity', (speed) => {
    const seen = measure(speed, BLOCK_S)
    expect(seen.max * STEP).toBeLessThanOrEqual(LIMITS[speed].max * STEP)
    expect(seen.turn).toBeLessThan(2) // высот окна на с²: рывков скорости нет
  })

  it('raises the real mean speed of a block together with the limit', () => {
    const calm = measure('calm', BLOCK_S)
    const fast = measure('fast', BLOCK_S)
    const very = measure('very_fast', BLOCK_S)
    expect(calm.mean).toBeCloseTo(0.062, 3)
    expect(fast.mean / calm.mean).toBeGreaterThan(2)
    expect(very.mean / calm.mean).toBeGreaterThan(3)
    expect(fast.reversals).toBeGreaterThan(calm.reversals * 1.4)
    expect(very.reversals).toBeGreaterThan(fast.reversals * 1.3)
  })

  it.each(DOT_SPEEDS)('%s really moves within one block, in both directions', (speed) => {
    const path = times(BLOCK_S).map((t) => dotPosition(t, speed))
    for (const axis of ['x', 'y'] as const) {
      expect(Math.max(...path.map((p) => p[axis]))).toBeGreaterThan(0.04)
      expect(Math.min(...path.map((p) => p[axis]))).toBeLessThan(-0.04)
    }
  })
})

describe('the way back to the centre after a task block', () => {
  const from = { x: 0.12, y: -0.13 }

  it('starts where the dot stopped, arrives in under a second and stays', () => {
    expect(RETURN_S).toBeGreaterThanOrEqual(0.8)
    expect(RETURN_S).toBeLessThanOrEqual(1)
    expect(returnPosition(from, 0)).toEqual(from)
    expect(returnPosition(from, -1)).toEqual(from)
    for (const t of [RETURN_S, RETURN_S + 5]) {
      expect(returnPosition(from, t)).toEqual({ x: 0, y: 0 })
    }
  })

  it('goes straight, eases in and out and never jumps', () => {
    const path = times(RETURN_S).map((t) => returnPosition(from, t))
    const steps = path.slice(1).map((p, i) => Math.hypot(p.x - path[i]!.x, p.y - path[i]!.y))
    const peak = Math.max(...steps)
    expect(peak / STEP).toBeLessThanOrEqual((1.5 * Math.hypot(from.x, from.y)) / RETURN_S + 1e-9)
    expect(steps[0]).toBeLessThan(peak * 0.1)
    expect(steps.at(-2)).toBeLessThan(peak * 0.1)
    for (const p of path) expect(p.x * from.y).toBeCloseTo(p.y * from.x, 12)
  })
})

describe('the schedule of the blocks', () => {
  it('plans four blocks of 15 s', () => {
    expect([BLOCK_S, BLOCKS_TOTAL]).toEqual([15, 4])
  })
})
