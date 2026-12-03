// Запуск стенда после сохранения настройки и понятные шаги калибровки.
import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { CalibrationScreen } from './CalibrationScreen.tsx'
import { baselineStep, calibrating, step } from './calibrationFixtures.ts'
import { BASELINE_S } from './calibration.ts'
import type { CalibratingState } from './calibration.ts'
import { SetupScreen } from './SetupScreen.tsx'
import * as t from './texts.ts'
import type { CalibrationStepView, SensorEntry, StateView } from './types.ts'

type SetupState = Extract<StateView, { kind: 'setup' }>

const brainbit: SensorEntry = {
  id: 'AA:01',
  name: 'BrainBit',
  kind: 'brainbit',
  serial: 'BB-1',
  address: 'AA:01',
  rssi: -50,
  in_range: true,
  age_s: 0,
  role: 'eeg',
  link: 'connected',
  battery: 80,
  contact: null,
  signal: true,
  level: null,
  error: null,
}

const setup = (over: Partial<SetupState> = {}): SetupState => ({
  kind: 'setup',
  phase: 'ok',
  error: null,
  discipline: 'darts',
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
  roles: ['eeg'],
  roles_known: true,
  // всё найденное назначено, поиск остановлен: именно тут раньше появлялось «Датчики не найдены»
  sensors: { phase: 'stopped', error: null, devices: [brainbit] },
  scan: { seconds: 15, phase: 'idle', devices: [], error: null },
  ...over,
})

describe('setup screen while the station restarts', () => {
  it('replaces the buttons with the launch block and locks the form', () => {
    render(<SetupScreen state={setup({ phase: 'saved' })} send={vi.fn()} />)
    const launch = screen.getByTestId('setup-launch')
    expect(launch.querySelector('.scan-spinner')).toBeTruthy()
    expect([...launch.querySelectorAll('li')].map((li) => li.textContent)).toEqual([
      'Настройки сохранены',
      'Отпускаем датчики',
      'Запускаем стенд…',
    ])
    expect(launch.querySelector('li svg')).toBeTruthy() // галочка у сохранения
    const actions = document.querySelector('.setup-actions')
    expect(actions?.getAttribute('aria-hidden')).toBe('true')
    expect(screen.queryByRole('button', { name: /Сохранить и запустить/ })).toBeNull()
    const fields = screen.getByLabelText(/Адрес сервера/).closest('fieldset')
    expect(fields?.disabled).toBe(true)
  })

  it('keeps the last sensor list and does not claim that nothing was found', () => {
    render(<SetupScreen state={setup({ phase: 'saved' })} send={vi.fn()} />)
    expect(screen.getByTestId('role-eeg').textContent).toContain('BrainBit')
    expect(screen.queryByTestId('sensors-none')).toBeNull()
    expect(document.body.textContent).not.toContain('Датчики не найдены')
  })

  it('says nothing was found only when no sensor is on the air', () => {
    const { rerender } = render(<SetupScreen state={setup()} send={vi.fn()} />)
    expect(screen.queryByTestId('sensors-none')).toBeNull() // единственный найденный назначен роли
    const away = { ...brainbit, in_range: false, age_s: 30 }
    rerender(<SetupScreen state={setup({ sensors: { phase: 'stopped', error: null, devices: [away] } })} send={vi.fn()} />)
    expect(screen.getByTestId('sensors-none')).toBeTruthy()
  })

  it('has no launch block and an open form before saving', () => {
    render(<SetupScreen state={setup()} send={vi.fn()} />)
    expect(screen.queryByTestId('setup-launch')).toBeNull()
    expect(screen.getByLabelText(/Адрес сервера/).closest('fieldset')?.disabled).toBe(false)
    expect(screen.getByRole('button', { name: /Сохранить и запустить/ })).toBeTruthy()
  })

  it('offers no EEG method choice, only the task', () => {
    render(<SetupScreen state={setup()} send={vi.fn()} />)
    expect(screen.queryByTestId('eeg-method')).toBeNull()
    expect(document.body.textContent).not.toMatch(/Метод ЭЭГ|Emotions/)
    expect(screen.getByTestId('eeg-task')).toBeTruthy()
  })

  it('sends the check without an EEG method', () => {
    const send = vi.fn()
    render(<SetupScreen state={setup({ phase: 'form' })} send={send} />)
    fireEvent.click(screen.getByRole('button', { name: 'Проверить подключение' }))
    expect(send.mock.calls[0]?.[0].value).not.toHaveProperty('eeg_method')
  })
})

const done = { status: 'done' as const }
const rest = (over: Partial<CalibrationStepView> = {}) => baselineStep({ title: 'Калибровка ЭЭГ: покой', ...over })
const task = (over: Partial<CalibrationStepView> = {}) =>
  step({ id: 'eeg_focus', title: 'Калибровка ЭЭГ: задача', step: 'focus', signals: ['eeg'], segments_total: 1, ...over })

function show(over: Partial<CalibratingState>, discipline = 'darts') {
  render(
    <CalibrationScreen
      state={calibrating(over)}
      discipline={discipline}
      config={{ url: 'http://127.0.0.1:1', token: 'abcdefgh' }}
      send={vi.fn()}
    />,
  )
}

describe('calibration steps are named', () => {
  beforeEach(() => {
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null)
  })
  afterEach(() => {
    vi.restoreAllMocks()
  })

  const number = () => screen.getByTestId('step-number').textContent

  it('numbers the muscle step without announcing the task yet', () => {
    show({ steps: [step({ status: 'running', phase: 'tense' }), rest(), task()], current: 'emg' })
    expect(number()).toBe('Шаг 1 из 3 · ЭМГ')
    expect(screen.queryByTestId('next-step')).toBeNull()
  })

  it('numbers the rest and says what comes next, both in the countdown and on the panel', () => {
    show({ stage: 'countdown', steps: [step(done), rest({ countdown_s: 5 }), task()], current: 'eeg' })
    expect(number()).toBe('Шаг 2 из 3 · ЭЭГ: покой')
    expect(screen.getByTestId('next-step').textContent).toBe('Дальше: счёт в уме, 20 с')
  })

  it('announces aiming with the eyes on the rest panel', () => {
    show({ eeg_task: 'gaze', steps: [step(done), rest({ status: 'running' }), task()], current: 'eeg' })
    expect(screen.getByTestId('next-step').textContent).toBe('Дальше: прицеливание взглядом, 20 с')
    expect(document.querySelector('.phase-baseline')).toBeTruthy()
  })

  it('promises nothing when there is no task step or it is skipped', () => {
    show({ steps: [step(done), rest({ status: 'running' }), task({ status: 'skipped' })], current: 'eeg' })
    expect(screen.queryByTestId('next-step')).toBeNull()
  })

  it('gives the task its own title and colour and keeps the dot', () => {
    show({ steps: [step(done), rest(done), task({ status: 'running' })], current: 'eeg_focus' })
    expect(number()).toBe('Шаг 3 из 3 · ЭЭГ: задача')
    expect(screen.getByText('Задача: счёт в уме')).toBeTruthy()
    expect(document.querySelector('.phase-focus .baseline-dot')).toBeTruthy()
    expect(document.querySelector('.phase-baseline')).toBeNull()
    expect(screen.getByText('Не шевелите губами, глаза открыты')).toBeTruthy()
    expect(screen.queryByTestId('next-step')).toBeNull()
  })

  it.each([
    ['count', 'Молча считайте: 100 − 7 − 7 и дальше'],
    ['gaze', 'Смотрите в центр мишени и мысленно прицеливайтесь'],
  ])('explains the task during the countdown (%s)', (eeg_task, text) => {
    show({ eeg_task, stage: 'countdown', steps: [step(done), rest(done), task({ countdown_s: 4 })], current: 'eeg_focus' })
    expect(screen.getByText(text)).toBeTruthy()
    expect(document.querySelector('.phase-focus')).toBeTruthy()
    expect(screen.getByText(/глаза открыты/)).toBeTruthy()
    expect(screen.getByTestId('big-digit').textContent).toBe('4')
  })

  it('keeps the sensor name for a football step', () => {
    show(
      {
        steps: [
          step({ id: 'emg_left', title: 'Датчик 1 (влево)', signals: ['emg_left'], status: 'running' }),
          step({ id: 'emg_right', title: 'Датчик 2 (вправо)', signals: ['emg_right'] }),
        ],
        current: 'emg_left',
      },
      'football',
    )
    expect(number()).toBe('Шаг 1 из 2 · Датчик 1 (влево)')
  })
})

describe('the announced task length', () => {
  it('comes from the one constant of the EEG step', () => {
    expect(t.CALIB.focus.count.next(7)).toBe('Дальше: счёт в уме, 7 с')
    expect(t.CALIB.focus.gaze.next(BASELINE_S)).toBe('Дальше: прицеливание взглядом, 20 с')
  })
})
