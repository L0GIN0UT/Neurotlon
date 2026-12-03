import { describe, expect, it } from 'vitest'
import {
  AREA_RADIUS,
  BLOCK_S,
  BLOCKS_TOTAL,
  dotPosition,
  isRing,
  MAX_SPEED,
  MOTION_HZ,
  ringTimes,
} from './eegDot.ts'

const STEP = 0.01
const times = (seconds: number) => Array.from({ length: Math.round(seconds / STEP) + 1 }, (_, i) => i * STEP)

/** Повторяемые «случайные» числа для расписания колец. */
function seeded(seed: number): () => number {
  let state = (seed * 7_919_113) % 2147483647
  return () => {
    state = (state * 48271) % 2147483647
    return state / 2147483647
  }
}

describe('moving dot trajectory', () => {
  it('starts in the centre and eases out of it', () => {
    expect(dotPosition(0)).toEqual({ x: 0, y: 0 })
    const first = dotPosition(0.1)
    expect(Math.hypot(first.x, first.y) / 0.1).toBeLessThan(0.02)
    expect(dotPosition(-1)).toEqual({ x: 0, y: 0 })
  })

  it('stays inside the circle around the centre and below the speed limit', () => {
    let previous = dotPosition(0)
    let speed = 0
    let reach = 0
    for (const t of times(600).slice(1)) {
      const next = dotPosition(t)
      speed = Math.max(speed, Math.hypot(next.x - previous.x, next.y - previous.y) / STEP)
      reach = Math.max(reach, Math.hypot(next.x, next.y))
      previous = next
    }
    expect(reach).toBeLessThanOrEqual(AREA_RADIUS)
    expect(reach).toBeGreaterThan(AREA_RADIUS * 0.7)
    expect(speed).toBeLessThanOrEqual(MAX_SPEED)
    expect(AREA_RADIUS).toBe(0.15)
    expect(MAX_SPEED).toBe(0.16)
  })

  it('really moves within one block, in both directions', () => {
    const path = times(BLOCK_S).map(dotPosition)
    for (const axis of ['x', 'y'] as const) {
      expect(Math.max(...path.map((p) => p[axis]))).toBeGreaterThan(0.04)
      expect(Math.min(...path.map((p) => p[axis]))).toBeLessThan(-0.04)
    }
  })

  it('adds two sines per axis with different frequencies in the allowed band', () => {
    const all = [...MOTION_HZ.x, ...MOTION_HZ.y]
    expect(all).toHaveLength(4)
    expect(new Set(all).size).toBe(4)
    for (const hz of all) {
      expect(hz).toBeGreaterThanOrEqual(0.08)
      expect(hz).toBeLessThanOrEqual(0.21)
    }
  })
})

describe('ring moments', () => {
  const runs = Array.from({ length: 300 }, (_, i) => i + 1)

  it('plans four blocks of 15 s', () => {
    expect([BLOCK_S, BLOCKS_TOTAL]).toEqual([15, 4])
  })

  it('turns the moving dot into a ring 2-3 times, not early and far apart', () => {
    const counts = new Set<number>()
    for (const seed of runs) {
      const rings = ringTimes('moving', seeded(seed))
      counts.add(rings.length)
      expect(rings[0]!.at).toBeGreaterThanOrEqual(3)
      for (const [i, ring] of rings.entries()) {
        expect(ring.s).toBe(0.5)
        expect(ring.at + ring.s).toBeLessThanOrEqual(BLOCK_S)
        const before = rings[i - 1]
        if (before) expect(ring.at - (before.at + before.s)).toBeGreaterThanOrEqual(3 - 1e-9)
      }
    }
    expect([...counts].sort()).toEqual([2, 3])
  })

  it('changes the still dot 4-6 times for 0.3-0.5 s', () => {
    const counts = new Set<number>()
    for (const seed of runs) {
      const rings = ringTimes('still', seeded(seed))
      counts.add(rings.length)
      for (const [i, ring] of rings.entries()) {
        expect(ring.s).toBeGreaterThanOrEqual(0.3)
        expect(ring.s).toBeLessThanOrEqual(0.5)
        expect(ring.at).toBeGreaterThanOrEqual(1)
        expect(ring.at + ring.s).toBeLessThanOrEqual(BLOCK_S)
        const before = rings[i - 1]
        if (before) expect(ring.at - (before.at + before.s)).toBeGreaterThanOrEqual(1 - 1e-9)
      }
    }
    expect([...counts].sort()).toEqual([4, 5, 6])
  })

  it('copes with the extremes of the random source', () => {
    for (const value of [0, 0.999999]) {
      for (const variant of ['moving', 'still'] as const) {
        const rings = ringTimes(variant, () => value)
        expect(rings.at(-1)!.at + rings.at(-1)!.s).toBeLessThanOrEqual(BLOCK_S)
      }
    }
  })

  it('tells whether the dot is a ring at a moment', () => {
    const rings = [{ at: 3, s: 0.5 }]
    expect([2.99, 3, 3.49, 3.5].map((t) => isRing(rings, t))).toEqual([false, true, true, false])
    expect(isRing([], 4)).toBe(false)
  })
})
