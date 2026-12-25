import { fireEvent, render, renderHook, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { SetupScreen } from './SetupScreen.tsx'
import type { CuePlayer } from './sound.ts'
import type { CalibrationStepView, StateView } from './types.ts'
import { beatOf, useCalibrationSound } from './useCalibrationSound.ts'

const step = (over: Partial<CalibrationStepView> = {}): CalibrationStepView => ({
  id: 'eeg',
  step: 'blocks',
  signals: ['eeg'],
  status: 'running',
  progress: 0,
  segment: 1,
  segments_total: 4,
  phase: 'closed',
  phase_left_s: 15,
  reason_text: null,
  prep_left_s: null,
  ...over,
})

const fakePlayer = () => {
  const play = vi.fn()
  return { player: { play, prime: vi.fn() } as unknown as CuePlayer, play }
}

describe('звук на ходе калибровки ЭЭГ', () => {
  it('beatOf округляет отсчёт вверх, как экран', () => {
    expect(beatOf(step({ prep_left_s: 2.1 })).prepLeft).toBe(3)
    expect(beatOf(step({ prep_left_s: 0.2 })).prepLeft).toBe(1)
    expect(beatOf(step({ phase: 'tense' })).phase).toBeNull()
  })

  it('играет «закройте» в момент начала блока и «готово» в конце, с заданной громкостью', () => {
    const { player, play } = fakePlayer()
    const settings = { enabled: true, volume: 40, ticks: false }
    const { rerender } = renderHook(({ s }) => useCalibrationSound(s, settings, player), {
      initialProps: { s: step({ prep_left_s: 1 }) as CalibrationStepView | undefined },
    })
    expect(play).not.toHaveBeenCalled()
    rerender({ s: step({ prep_left_s: null }) })
    expect(play).toHaveBeenCalledWith('close', 40)
    rerender({ s: step({ prep_left_s: null, phase_left_s: 10 }) })
    expect(play).toHaveBeenCalledTimes(1)
    rerender({ s: step({ status: 'done', phase: null }) })
    expect(play).toHaveBeenLastCalledWith('done', 40)
  })

  it('выключенный звук молчит', () => {
    const { player, play } = fakePlayer()
    const settings = { enabled: false, volume: 60, ticks: true }
    const { rerender } = renderHook(({ s }) => useCalibrationSound(s, settings, player), {
      initialProps: { s: step({ prep_left_s: 1 }) },
    })
    rerender({ s: step() })
    expect(play).not.toHaveBeenCalled()
  })

  it('тики играют только при включённой настройке', () => {
    const { player, play } = fakePlayer()
    const settings = { enabled: true, volume: 60, ticks: true }
    const { rerender } = renderHook(({ s }) => useCalibrationSound(s, settings, player), {
      initialProps: { s: step({ status: 'pending', phase: null }) },
    })
    rerender({ s: step({ prep_left_s: 3 }) })
    rerender({ s: step({ prep_left_s: 2 }) })
    expect(play.mock.calls.map((c) => c[0])).toEqual(['tick', 'tick'])
  })
})

type SetupState = Extract<StateView, { kind: 'setup' }>

const setup = (discipline: string, extra: Partial<SetupState['form']> = {}): SetupState => ({
  kind: 'setup',
  phase: 'form',
  error: null,
  discipline,
  players_needed: 1,
  form: {
    server_url: 'https://h',
    game_path: '',
    ca_file: '',
    camera: '',
    sensors: 'hardware',
    circle_hold_s: 2,
    circle_expand_s: 3,
    neuroplay_path: 'x.exe',
    single_sensor: false,
    record_signals: false,
    reach_force: 0.6,
    ...extra,
  },
  has_token: true,
  games_bundled: true,
  game: '',
  sensors_available: true,
  roles: [],
  scan: { seconds: 15, phase: 'idle', devices: [], error: null },
})

describe('настройки звука на экране стенда', () => {
  it('есть у дартса: включён, 60 %, тиков нет', () => {
    render(<SetupScreen state={setup('darts')} send={vi.fn()} />)
    const box = screen.getByTestId('calibration-sound')
    expect(box.querySelectorAll('input[type=checkbox]')[0]).toHaveProperty('checked', true)
    expect(screen.getByTestId('sound-volume').textContent).toBe('60 %')
    expect(box.querySelectorAll('input[type=checkbox]')[1]).toHaveProperty('checked', false)
  })

  it.each(['football', 'pong'])('скрыты у другой станции (%s)', (discipline) => {
    render(<SetupScreen state={setup(discipline)} send={vi.fn()} />)
    expect(screen.queryByTestId('calibration-sound')).toBeNull()
  })

  it('громкость и флаги уходят в проверку подключения', () => {
    const send = vi.fn()
    render(<SetupScreen state={setup('darts')} send={send} />)
    const [toggle, ticks] = screen.getByTestId('calibration-sound').querySelectorAll('input[type=checkbox]')
    fireEvent.change(screen.getByRole('slider'), { target: { value: '35' } })
    fireEvent.click(toggle!)
    fireEvent.click(ticks!)
    fireEvent.click(screen.getByRole('button', { name: 'Проверить подключение' }))
    expect(send.mock.calls.at(-1)?.[0]).toMatchObject({
      value: { calibration_sound: false, sound_volume: 35, sound_ticks: true },
    })
  })

  it('при выключенном звуке громкость и тики недоступны', () => {
    render(<SetupScreen state={setup('darts', { calibration_sound: false })} send={vi.fn()} />)
    expect(screen.getByRole('slider')).toHaveProperty('disabled', true)
  })

  it('кнопка «Проверить звук» есть', () => {
    render(<SetupScreen state={setup('darts')} send={vi.fn()} />)
    expect(screen.getByRole('button', { name: 'Проверить звук' })).toBeTruthy()
  })
})
