// Экраны станции по новой методике: настройка задачи ЭЭГ, футбол с двумя датчиками, проверка сигнала,
// результат, замечания сервера и настройки стенда.
import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import launchSchema from '../../../shared/game-launch.schema.json'
import { checkTips, countdownTitle, parseFrames, SignalStore, DEFAULT_REACH_FORCE, REACH_PERCENTS, strikeText } from './calibration.ts'
import { calibrating, eegStep, step } from './calibrationFixtures.ts'
import { StationApp } from './StationApp.tsx'
import type { CalibrationStepView, SensorEntry, Snapshot, StateView } from './types.ts'

class FakeEventSource {
  static all: FakeEventSource[] = []
  static readonly CLOSED = 2
  onopen: (() => void) | null = null
  onerror: (() => void) | null = null
  onmessage: ((event: MessageEvent<string>) => void) | null = null
  readyState = 1
  readonly url: string
  constructor(url: string) {
    this.url = url
    FakeEventSource.all.push(this)
  }
  close(): void {
    this.readyState = FakeEventSource.CLOSED
  }
  emitRaw(data: unknown): void {
    this.onmessage?.(new MessageEvent('message', { data: JSON.stringify(data) }))
  }
  static find(part: string): FakeEventSource | undefined {
    return FakeEventSource.all.find((s) => s.url.includes(part))
  }
}

function snapshot(state: StateView, discipline = 'darts', warnings: string[] = []): Snapshot {
  return { discipline, players_needed: 1, status: { pending: 0, rejected: 0, online: true, warnings }, state }
}

const left = (over: Partial<CalibrationStepView> = {}) =>
  step({ id: 'emg_left', title: 'Датчик 1 (влево)', signals: ['emg_left'], ...over })
const right = (over: Partial<CalibrationStepView> = {}) =>
  step({ id: 'emg_right', title: 'Датчик 2 (вправо)', signals: ['emg_right'], ...over })

const done = { status: 'done' as const }

let fetchMock: ReturnType<typeof vi.fn>
const sent = () => fetchMock.mock.calls.map((call) => JSON.parse((call[1] as RequestInit).body as string))

async function show(state: StateView, discipline = 'darts', warnings: string[] = []) {
  render(<StationApp />)
  act(() => FakeEventSource.find('/api/events')?.emitRaw(snapshot(state, discipline, warnings)))
}

beforeEach(() => {
  vi.stubGlobal('EventSource', FakeEventSource)
  fetchMock = vi.fn().mockResolvedValue({ ok: true })
  vi.stubGlobal('fetch', fetchMock)
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null)
  window.history.pushState({}, '', '/station.html?port=8799&token=abcdefgh')
})
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  FakeEventSource.all = []
})

describe('football with two sensors', () => {
  const sensors = [
    { signal: 'emg_left', title: '1 (влево)', status: 'connected', state: 'connected', battery: 90 },
    { signal: 'emg_right', title: '2 (вправо)', status: 'connected', state: 'connected', battery: 80 },
  ]
  const state = (over: Parameters<typeof calibrating>[0]) =>
    calibrating({ sensors, current: 'emg_left', ...over })

  it('calibrates one sensor at a time, without the pong lanes', async () => {
    await show(state({ steps: [left({ status: 'running', phase: 'tense', phase_left_s: 3 }), right()] }), 'football')
    expect(await screen.findByText('НАПРЯГИТЕ')).toBeTruthy()
    expect(screen.getAllByText('Датчик 1 (влево)').length).toBeGreaterThan(0)
    expect(screen.getByText('Датчик 1 (влево): подключён, 90 %')).toBeTruthy()
    expect(document.querySelector('.pong-lanes')).toBeNull()
    expect(document.body.textContent).not.toContain('Игрок')
  })

  it('names the next sensor in the countdown', async () => {
    await show(
      state({ stage: 'countdown', current: 'emg_right', steps: [left(done), right({ countdown_s: 5 })] }),
      'football',
    )
    expect(await screen.findByText('Приготовьтесь: Датчик 2 (вправо)')).toBeTruthy()
  })

  it('checks both tracks, shows the strike force and redoes one sensor', async () => {
    await show(state({ steps: [left(done), right(done)], ready: true, current: null }), 'football')
    await screen.findByText('Проверка сигнала')
    expect(screen.getByTestId('strike-emg_left').textContent).toBe('Датчик 1 (влево)ждём рывок')
    const stream = FakeEventSource.find('/api/signals')
    act(() =>
      stream?.emitRaw({
        gen: 1,
        samples: [{ t_ms: 1000, signals: { emg_left: { v: 0.5, ok: true }, emg_right: { v: 0.1, ok: true } } }],
        bursts: [{ signal: 'emg_left', t_ms: 700 }],
        strikes: [
          { signal: 'emg_left', t_ms: 990, force: 0.64 },
          { signal: 'emg_right', t_ms: 995, force: 0.31 },
        ],
      }),
    )
    expect(screen.getByTestId('strike-emg_left').textContent).toBe('Датчик 1 (влево)0,64: долетит')
    expect(screen.getByTestId('strike-emg_right').textContent).toBe('Датчик 2 (вправо)0,31: не долетит')
    fireEvent.click(screen.getByRole('button', { name: 'Датчик 2 заново' }))
    expect(sent()).toEqual([{ action: 'calibration_retry', value: 'emg_right' }])
    expect(screen.queryByRole('button', { name: /ЭЭГ/ })).toBeNull()
    expect(document.body.textContent).not.toMatch(/мозг/i)
  })

  it('has one muscle button in the single sensor mode', async () => {
    await show(state({ steps: [step(done)], ready: true, current: null, sensors: [] }), 'football')
    expect(await screen.findByRole('button', { name: 'Перекалибровать ЭМГ' })).toBeTruthy()
    expect(screen.getByTestId('strike-emg')).toBeTruthy()
  })
})

describe('signal model', () => {
  it('keeps the last strike of every sensor and forgets them on a new bridge', () => {
    const store = new SignalStore()
    const frames = parseFrames({ samples: [], strikes: [{ signal: 'emg', t_ms: 5, force: 2 }] })
    store.apply({ gen: 1, frames }, 0)
    expect(store.lastStrikes()).toEqual({ emg: 1 })
    store.apply({ gen: 2, frames: [] }, 1)
    expect(store.lastStrikes()).toEqual({})
  })

  it('keeps the chart when a frame carries only a strike', () => {
    const store = new SignalStore()
    const sample = { t_ms: 500_000, signals: { emg: { v: 0.4, ok: true } } }
    store.apply({ gen: 1, frames: parseFrames({ samples: [sample] }) }, 0)
    store.apply({ gen: 1, frames: parseFrames({ samples: [], strikes: [{ signal: 'emg', t_ms: 500_100, force: 0.5 }] }) }, 1)
    expect(store.samples('emg')).toHaveLength(1)
    expect(store.lastStrikes()).toEqual({ emg: 0.5 })
  })

  it('takes the default reach threshold and its bounds from the shared contract', () => {
    const reach = launchSchema.$defs.ReachForce
    expect(DEFAULT_REACH_FORCE).toBe(reach.default)
    expect(REACH_PERCENTS[0]).toBe(reach.minimum * 100)
    expect(REACH_PERCENTS.at(-1)).toBe(reach.maximum * 100)
    expect(REACH_PERCENTS).toHaveLength(12)
    expect(strikeText(0.6)).toBe('долетит')
    expect(strikeText(0.599)).toBe('не долетит')
    expect(strikeText(0.4, 0.35)).toBe('долетит')
    expect(strikeText(0.85, 0.9)).toBe('не долетит')
  })

  it('names the countdown and picks the tips by discipline', () => {
    expect(countdownTitle(eegStep())).toBe('скоро начнётся калибровка ЭЭГ')
    expect(countdownTitle(left())).toBe('Датчик 1 (влево)')
    const pong = calibrating({ steps: [step({ signals: ['emg_left', 'emg_right'] })] })
    expect(checkTips('pong', pong)).toEqual(['Напрягите мышцу с датчиком: линия растёт. Расслабьте: падает'])
    const counting = calibrating({ eeg_task: 'count', steps: [step(), eegStep()] })
    expect(checkTips('darts', counting)[1]).toBe('Снова молча считайте: линия ЭЭГ растёт')
    const skipped = calibrating({ eeg_task: 'count', steps: [step(), eegStep({ status: 'skipped' })] })
    expect(checkTips('darts', skipped)[1]).toBe('Сосредоточьтесь: линия ЭЭГ растёт')
  })
})

describe('result and server warnings', () => {
  it('shows snake, goal and sets under the result lines', async () => {
    await show(
      {
        kind: 'done',
        lines: ['NT07: 6 очк.'],
        details: ['Змейка: 4 · Ворота: 2'],
        seconds_left: 5,
        seconds_total: 5,
      },
      'football',
    )
    expect(await screen.findByText('Змейка: 4 · Ворота: 2')).toBeTruthy()
  })

  it('keeps the warning on the screen until the volunteer reads it', async () => {
    await show({ kind: 'idle', input: '', notice: null, taken: [] }, 'pong', [
      'NT03: счёт по сетам не по настройкам понга. Результат принят, сообщите администратору',
    ])
    const banner = await screen.findByTestId('server-warnings')
    expect(banner.textContent).toContain('счёт по сетам')
    fireEvent.click(within(banner).getByRole('button', { name: 'Понятно' }))
    expect(sent()).toEqual([{ action: 'dismiss_warnings' }])
  })
})

describe('Enter on a secondary button', () => {
  const press = (name: string) => {
    const button = screen.getByRole('button', { name })
    button.focus()
    // `false`: обработчик станции отменил бы нажатие самой кнопки
    return fireEvent.keyDown(button, { key: 'Enter' })
  }

  it.each([
    ['idle', { kind: 'idle', input: '4', notice: null, taken: [] }],
    ['problem', { kind: 'problem', reason: 'Игра упала', players: [] }],
  ] as [string, StateView][])('is left to the button on the %s screen', async (_, state) => {
    await show(state, 'pong', ['замечание'])
    await screen.findByTestId('server-warnings')
    expect(press('Понятно')).toBe(true)
    expect(sent()).toEqual([])
  })

  it('keeps the focus away from the keypad after a mouse click', async () => {
    await show({ kind: 'idle', input: '', notice: null, taken: [] })
    const digit = await screen.findByRole('button', { name: '7' })
    expect(fireEvent.mouseDown(digit)).toBe(false)
  })
})

describe('station settings on the setup screen', () => {
  const callibri: SensorEntry = {
    id: 'AA',
    name: 'Callibri',
    kind: 'callibri',
    serial: 'C-1',
    address: 'AA',
    rssi: -50,
    in_range: true,
    age_s: 0,
    role: null,
    link: null,
    battery: null,
    contact: null,
    signal: false,
    level: null,
    error: null,
  }

  type Setup = Extract<StateView, { kind: 'setup' }>

  const setup = (over: Partial<Setup> = {}): Setup => ({
    kind: 'setup',
    phase: 'form',
    error: null,
    discipline: 'football',
    players_needed: 1,
    form: {
      server_url: 'https://h',
      game_path: '',
      ca_file: '',
      camera: '',
      sensors: 'hardware',
      eeg_task: 'count',
      single_sensor: false,
      record_signals: false,
      reach_force: 0.6,
    },
    has_token: true,
    games_bundled: true,
    game: '',
    sensors_available: true,
    roles: ['emg_left', 'emg_right'],
    roles_known: true,
    roles_hint: null,
    sensors: { phase: 'stopped', error: null, devices: [callibri] },
    scan: { seconds: 15, phase: 'idle', devices: [], error: null },
    ...over,
  })

  it('names the football roles, shows the hint and has no EEG settings', async () => {
    await show(setup({ roles_hint: 'Футбол больше не использует ЭЭГ' }), '')
    expect(await screen.findByTestId('role-emg_left')).toBeTruthy()
    expect(screen.getByTestId('role-emg_left').textContent).toContain('Датчик 1 (влево)')
    expect(screen.getByTestId('role-emg_right').textContent).toContain('Датчик 2 (вправо)')
    expect(screen.getByTestId('roles-hint').textContent).toContain('ЭЭГ')
    expect(screen.queryByTestId('eeg-method')).toBeNull()
    expect(screen.queryByTestId('eeg-task')).toBeNull()
  })

  it('sends the form again when the single sensor mode is toggled', async () => {
    await show(setup(), '')
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Один датчик (запасной режим)' }))
    expect(sent()).toHaveLength(1)
    expect(sent()[0]).toMatchObject({ action: 'setup_form', value: { single_sensor: true } })
  })

  it('shows the saved single sensor mode and lets the station switch it off', async () => {
    const saved = setup({ roles: ['emg'] })
    await show({ ...saved, form: { ...saved.form, single_sensor: true } }, '')
    const box = await screen.findByRole<HTMLInputElement>('checkbox', { name: 'Один датчик (запасной режим)' })
    expect(box.checked).toBe(true)
    expect(box.disabled).toBe(false)
    expect(document.body.textContent).not.toMatch(/админке для всех/)
    fireEvent.click(box)
    expect(sent().at(-1)).toMatchObject({ action: 'setup_form', value: { single_sensor: false } })
  })

  const darts = (eeg_task: string, attention_dot = 'moving') => {
    const base = setup({ discipline: 'darts', roles: ['eeg', 'emg'] })
    return { ...base, form: { ...base.form, eeg_task, attention_dot } }
  }
  const choose = (field: string, option: string) => {
    fireEvent.click(screen.getByRole('combobox', { name: field }))
    fireEvent.click(screen.getByRole('option', { name: option }))
  }

  it('offers attention to the dot by default and the way the dot behaves', async () => {
    await show(darts('attention'), '')
    expect((await screen.findByRole('combobox', { name: 'Задача ЭЭГ' })).textContent).toContain(
      'Внимание к точке (по умолчанию)',
    )
    expect(screen.getByRole('combobox', { name: 'Точка на экране' }).textContent).toContain('Точка движется')
    choose('Точка на экране', 'Точка неподвижна и меняется')
    fireEvent.click(screen.getByRole('button', { name: 'Проверить подключение' }))
    expect(sent().at(-1)).toMatchObject({
      action: 'setup_check',
      value: { eeg_task: 'attention', attention_dot: 'still' },
    })
    expect(screen.queryByTestId('single-sensor')).toBeNull()
  })

  it('has no dot choice for counting and no trace of the old gaze task', async () => {
    await show(darts('attention'), '')
    await screen.findByRole('combobox', { name: 'Задача ЭЭГ' })
    choose('Задача ЭЭГ', 'Счёт в уме')
    expect(screen.queryByTestId('attention-dot')).toBeNull()
    expect(document.body.textContent).not.toMatch(/взгляд|мишен|100 −/i)
    fireEvent.click(screen.getByRole('button', { name: 'Проверить подключение' }))
    expect(sent().at(-1)).toMatchObject({ action: 'setup_check', value: { eeg_task: 'count' } })
  })
})
