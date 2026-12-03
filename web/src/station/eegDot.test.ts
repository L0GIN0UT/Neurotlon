import { describe, expect, it } from 'vitest'
import {
  AREA_RADIUS,
  BLOCK_S,
  BLOCKS_TOTAL,
  dotPosition,
  MAX_SPEED,
  MOTION_HZ,
} from './eegDot.ts'

const STEP = 0.01
const times = (seconds: number) => Array.from({ length: Math.round(seconds / STEP) + 1 }, (_, i) => i * STEP)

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

describe('the schedule of the blocks', () => {
  it('plans four blocks of 15 s', () => {
    expect([BLOCK_S, BLOCKS_TOTAL]).toEqual([15, 4])
  })
})
