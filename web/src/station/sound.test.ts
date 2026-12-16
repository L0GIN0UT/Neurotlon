import { describe, expect, it, vi } from 'vitest'
import {
  ATTACK_S,
  CuePlayer,
  LEAD_S,
  MASTER_GAIN,
  cuesFor,
  gainOf,
  playTest,
  tonesFor,
} from './sound.ts'
import type { Beat, ContextLike } from './sound.ts'

const beat = (over: Partial<Beat> = {}): Beat => ({
  running: true,
  done: false,
  segment: 1,
  phase: 'closed',
  prepLeft: null,
  ...over,
})

describe('cuesFor: звук по фазе от моста', () => {
  it('молчит при первом наблюдении: окно могло открыться посреди блока', () => {
    expect(cuesFor(null, beat(), true)).toEqual([])
  })

  it('«закройте» в начале закрытого блока, когда отсчёт кончился', () => {
    const prev = beat({ prepLeft: 1 })
    expect(cuesFor(prev, beat({ prepLeft: null }), false)).toEqual(['close'])
  })

  it('«откройте» в начале открытого блока', () => {
    const prev = beat({ phase: 'open', prepLeft: 1 })
    expect(cuesFor(prev, beat({ phase: 'open' }), false)).toEqual(['open'])
  })

  it('внутри блока ничего не играет, сколько бы раз ни пришло то же состояние', () => {
    expect(cuesFor(beat(), beat(), true)).toEqual([])
  })

  it('смена блока без отсчёта (мост не прислал подготовку) тоже даёт сигнал', () => {
    const prev = beat({ segment: 1, phase: 'open' })
    expect(cuesFor(prev, beat({ segment: 2, phase: 'closed' }), false)).toEqual(['close'])
  })

  it('на отсчёте тики 3-2-1 только если включены, по одному на секунду', () => {
    const at = (second: number | null): Beat => beat({ prepLeft: second })
    expect(cuesFor(at(null), at(3), true)).toEqual(['tick'])
    expect(cuesFor(at(3), at(3), true)).toEqual([])
    expect(cuesFor(at(3), at(2), true)).toEqual(['tick'])
    expect(cuesFor(at(2), at(2), false)).toEqual([])
    expect(cuesFor(at(3), at(2), false)).toEqual([])
  })

  it('тик не играет на отсчёте дольше трёх секунд', () => {
    expect(cuesFor(beat({ prepLeft: 5 }), beat({ prepLeft: 4 }), true)).toEqual([])
  })

  it('«готово» при завершении шага', () => {
    const next = beat({ running: false, done: true, phase: null })
    expect(cuesFor(beat(), next, false)).toEqual(['done'])
  })

  it('«готово» не играет, если шаг не шёл или не успешен', () => {
    const failed = beat({ running: false, done: false, phase: null })
    expect(cuesFor(beat(), failed, false)).toEqual([])
    const idle = beat({ running: false, phase: null })
    expect(cuesFor(idle, beat({ running: false, done: true, phase: null }), false)).toEqual([])
  })

  it('без названной фазы звука нет', () => {
    expect(cuesFor(beat({ prepLeft: 1 }), beat({ phase: null }), true)).toEqual([])
  })
})

describe('тона', () => {
  it('«закройте» идёт вниз, «откройте» вверх', () => {
    const [a, b] = tonesFor('close')
    expect(a && b && a.freq > b.freq).toBe(true)
    const [c, d] = tonesFor('open')
    expect(c && d && c.freq < d.freq).toBe(true)
  })

  it('«готово» — мажорное трезвучие из трёх одновременных нот', () => {
    const tones = tonesFor('done')
    expect(tones).toHaveLength(3)
    expect(new Set(tones.map((t) => t.at))).toEqual(new Set([0]))
    const [root, third, fifth] = tones.map((t) => t.freq)
    expect(third! / root!).toBeCloseTo(1.26, 1)
    expect(fifth! / root!).toBeCloseTo(1.5, 1)
  })

  it('тик короткий и тише остальных', () => {
    const [tick] = tonesFor('tick')
    expect(tick!.length).toBeLessThan(0.1)
    expect(tick!.peak).toBeLessThan(tonesFor('close')[0]!.peak)
  })

  it('громкость 0…100 % переводится в мягкий потолок и ограничивается', () => {
    expect(gainOf(0)).toBe(0)
    expect(gainOf(100)).toBeCloseTo(MASTER_GAIN)
    expect(gainOf(250)).toBeCloseTo(MASTER_GAIN)
    expect(gainOf(-5)).toBe(0)
    expect(gainOf(Number.NaN)).toBe(0)
    expect(gainOf(60)).toBeCloseTo(0.6 * MASTER_GAIN)
  })
})

interface Ramp {
  value: number
  time: number
}

function fakeContext(state = 'running') {
  const oscillators: { freq: number[]; starts: number[]; stops: number[]; gains: Ramp[] }[] = []
  const gains: Ramp[][] = []
  const ctx = {
    currentTime: 10,
    state,
    destination: {},
    resume: vi.fn(() =>
      Promise.resolve().then(() => {
        ctx.state = 'running'
      }),
    ),
    createOscillator: vi.fn(() => {
      const record = { freq: [] as number[], starts: [] as number[], stops: [] as number[], gains: [] as Ramp[] }
      oscillators.push(record)
      return {
        type: '',
        frequency: {
          value: 0,
          setValueAtTime: (v: number) => record.freq.push(v),
          linearRampToValueAtTime: () => undefined,
        },
        connect: () => {
          record.gains = gains[oscillators.length - 1] ?? []
        },
        start: (t: number) => record.starts.push(t),
        stop: (t: number) => record.stops.push(t),
      }
    }),
    createGain: vi.fn(() => {
      const ramps: Ramp[] = []
      gains.push(ramps)
      const push = (value: number, time: number) => ramps.push({ value, time })
      return {
        gain: { value: 0, setValueAtTime: push, linearRampToValueAtTime: push },
        connect: () => undefined,
      }
    }),
  }
  return { ctx: ctx as unknown as ContextLike & typeof ctx, oscillators }
}

describe('CuePlayer', () => {
  it('планирует тона с плавным началом и концом (без щелчков)', () => {
    const { ctx, oscillators } = fakeContext()
    new CuePlayer(() => ctx).play('close', 100)
    expect(oscillators).toHaveLength(2)
    const [first] = oscillators
    expect(first!.starts[0]).toBeCloseTo(10 + LEAD_S)
    const [start, peak, end] = first!.gains
    expect(start!.value).toBe(0)
    expect(peak!.value).toBeGreaterThan(0)
    expect(peak!.time - start!.time).toBeCloseTo(ATTACK_S)
    expect(end!.value).toBe(0)
    expect(first!.stops[0]!).toBeGreaterThan(end!.time)
  })

  it('громкость 0 не создаёт ни контекста, ни тонов', () => {
    const create = vi.fn()
    new CuePlayer(create).play('open', 0)
    expect(create).not.toHaveBeenCalled()
  })

  it('будит остановленный контекст и играет после resume', async () => {
    const { ctx, oscillators } = fakeContext('suspended')
    new CuePlayer(() => ctx).play('open', 60)
    expect(ctx.resume).toHaveBeenCalled()
    expect(oscillators).toHaveLength(0)
    await Promise.resolve()
    await Promise.resolve()
    expect(oscillators).toHaveLength(2)
  })

  it('без звуковой системы не падает', () => {
    const player = new CuePlayer(() => {
      throw new Error('нет звука')
    })
    expect(() => player.play('close', 60)).not.toThrow()
    expect(() => player.prime()).not.toThrow()
  })

  it('контекст создаётся один раз', () => {
    const { ctx } = fakeContext()
    const create = vi.fn(() => ctx)
    const player = new CuePlayer(create)
    player.prime()
    player.play('tick', 50)
    player.play('tick', 50)
    expect(create).toHaveBeenCalledTimes(1)
  })

  it('«проверить звук»: сначала «закройте», потом «откройте»', () => {
    vi.useFakeTimers()
    const player = { play: vi.fn() } as unknown as CuePlayer
    playTest(40, player, 900)
    expect(player.play).toHaveBeenCalledWith('close', 40)
    vi.advanceTimersByTime(900)
    expect(player.play).toHaveBeenLastCalledWith('open', 40)
    vi.useRealTimers()
  })
})
