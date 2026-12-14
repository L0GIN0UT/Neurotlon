// Экраны калибровки ЭЭГ по глазам: объяснение, что сказать участнику, точка, повтор и итог.
import { fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { CalibrationScreen } from './CalibrationScreen.tsx'
import type { CalibratingState } from './calibration.ts'
import { calibrating, eegStep, step } from './calibrationFixtures.ts'
import { commandForKey, openNeuroPlay } from './flow.ts'
import type { CalibrationStepView, Command, NeuroPlayView } from './types.ts'

const done = { status: 'done' as const }
const intro = calibrating({ stage: 'intro', current: 'eeg', steps: [step(done), eegStep({ stage: 'intro' })] })
const running = (over: Partial<CalibrationStepView>) =>
  calibrating({
    stage: 'running',
    current: 'eeg',
    steps: [step(done), eegStep({ status: 'running', stage: 'running', phase_left_s: 9, ...over })],
  })

const send = vi.fn<(command: Command) => void>()
const view = (state: CalibratingState, neuroplay: NeuroPlayView | null = null) => (
  <CalibrationScreen
    state={state}
    discipline="darts"
    config={{ url: 'http://127.0.0.1:1', token: 'abcdefgh' }}
    send={send}
    neuroplay={neuroplay}
  />
)

const centre = () => document.querySelector('.calib-main') as HTMLElement
const list = () => document.querySelector('.calib-steps') as HTMLElement
const text = () => centre().textContent ?? ''

beforeEach(() => {
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null)
  vi.stubGlobal('EventSource', class {
    close() {}
  })
})
afterEach(() => {
  send.mockClear()
  delete window.stationShell
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('the explanation', () => {
  it('says what the volunteer will say, without jargon, and starts by the button or Enter', () => {
    render(view(intro))
    expect(text()).toContain('«Откройте глаза» и «Закройте глаза»')
    expect(text()).toContain('смотрит на точку')
    expect(text()).not.toMatch(/мозг|рук|альфа|круг|счит/i)
    fireEvent.click(screen.getByRole('button', { name: 'Начать' }))
    expect(send).toHaveBeenCalledWith({ action: 'calibration_begin' })
    expect(commandForKey(intro, 'Enter')).toEqual({ action: 'calibration_begin' })
  })
})

describe('the blocks', () => {
  it.each([
    [2, 'closed', 'Скажите: закройте глаза'],
    [3, 'open', 'Скажите: откройте глаза'],
  ] as const)('before block %i says it big with a countdown', (segment, phase, command) => {
    render(view(running({ segment, phase, prep_left_s: 2.4 })))
    expect(screen.getByTestId('eeg-word').textContent).toBe(command)
    expect(text()).toContain('Запись начнётся через 3')
    if (phase === 'closed') expect(screen.getByTestId('eeg-prep').textContent).toBe('3')
  })

  it('shows a still dot while the eyes are open and names the next command', () => {
    render(view(running({ segment: 1, phase: 'open' })))
    expect(screen.getByTestId('calm-dot').getAttribute('style')).toBeNull()
    expect(screen.getByTestId('eeg-word').textContent).toBe('Глаза открыты')
    expect(text()).toContain('Дальше скажете: «Закройте глаза»')
  })

  it('has no dot while the eyes are closed and says when it is the last block', () => {
    render(view(running({ segment: 4, phase: 'closed' })))
    expect(screen.queryByTestId('calm-dot')).toBeNull()
    expect(screen.getByTestId('eeg-word').textContent).toBe('Глаза закрыты')
    expect(text()).toContain('Это последний блок')
  })

  it('keeps the block number and the seconds left in the step list', () => {
    render(view(running({ segment: 2, phase: 'closed', phase_left_s: 9 })))
    expect(within(list()).getByTestId('step-number').textContent).toBe('Блок 2 из 4')
    expect(within(list()).getByText('До смены')).toBeTruthy()
    expect(within(list()).getByTestId('countdown').textContent).toContain('9')
    expect(within(centre()).queryByTestId('countdown')).toBeNull()
  })
})

describe('after the blocks', () => {
  const failed = (over: Partial<CalibratingState> = {}) =>
    calibrating({
      current: 'eeg',
      steps: [step(done), eegStep({ status: 'failed', reason_text: 'мало чистого сигнала' })],
      ...over,
    })

  it('asks to open the eyes, shows the reason and repeats all blocks', () => {
    render(view(failed()))
    expect(screen.getByRole('alert').textContent).toContain('Сначала скажите участнику: откройте глаза')
    expect(screen.getByRole('alert').textContent).toContain('мало чистого сигнала')
    expect(screen.queryByRole('button', { name: 'Играть по упрощённой шкале' })).toBeNull()
    fireEvent.click(within(screen.getByRole('alert')).getByRole('button', { name: 'Повторить' }))
    expect(send).toHaveBeenCalledWith({ action: 'calibration_retry', value: 'eeg' })
  })

  it('offers the spare scale when the launcher allows it', () => {
    render(view(failed({ can_simplify: true })))
    fireEvent.click(screen.getByRole('button', { name: 'Играть по упрощённой шкале' }))
    fireEvent.click(screen.getByRole('button', { name: 'Да, разрешить' }))
    expect(send).toHaveBeenCalledWith({ action: 'calibration_simplified' })
  })

  it('checks the signal, asks to open the eyes and redoes the EEG as one step', () => {
    render(view(calibrating({ ready: true, current: null, steps: [step(done), eegStep(done)] })))
    expect(screen.getByTestId('open-eyes').textContent).toBe('Сначала скажите участнику: откройте глаза')
    expect(screen.getByText('Закройте глаза: линия ЭЭГ растёт. Откройте: падает')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Перекалибровать ЭЭГ' }))
    expect(send).toHaveBeenCalledWith({ action: 'calibration_retry', value: 'eeg' })
  })
})

describe('NeuroPlayPro while the sensors connect', () => {
  const connecting = calibrating({
    stage: 'connecting',
    current: 'emg',
    sensors: [{ signal: 'eeg', title: 'ЭЭГ', status: 'connecting', state: 'connecting', battery: null }],
  })

  it('says what to do and opens the program, stepping aside', () => {
    const stepAside = vi.fn(async () => {})
    window.stationShell = { pickFile: async () => null, stepAside }
    render(view(connecting, { phase: 'manual', can_open: true }))
    expect(screen.getByTestId('neuroplay').textContent).toContain('включите передачу LSL')
    fireEvent.click(screen.getByRole('button', { name: 'Открыть NeuroPlayPro' }))
    expect(stepAside).toHaveBeenCalled()
    expect(send).toHaveBeenCalledWith({ action: 'neuroplay_open' })
  })

  it('says it is starting and nothing more', () => {
    render(view(connecting, { phase: 'starting', can_open: true }))
    expect(screen.getByTestId('neuroplay').textContent).toContain('Запускаем NeuroPlayPro')
    expect(screen.getByTestId('neuroplay').textContent).not.toContain('Поток не найден')
  })

  it('has no button when the program is not installed', () => {
    render(view(connecting, { phase: 'not_installed', can_open: false }))
    expect(screen.getByTestId('neuroplay').textContent).toContain('не установлена')
    expect(screen.queryByRole('button', { name: 'Открыть NeuroPlayPro' })).toBeNull()
  })

  it('asks to switch the LSL filtering off when the launcher could not', () => {
    render(view(connecting, { phase: 'connected', can_open: true, filtered: true }))
    expect(screen.getByTestId('neuroplay').textContent).toContain('выключите фильтрацию данных в LSL')
  })

  it('works without the shell', () => {
    openNeuroPlay(send)
    expect(send).toHaveBeenCalledWith({ action: 'neuroplay_open' })
  })
})
