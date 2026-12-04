// Калибровка ЭЭГ кругами: пауза между кругами, номер круга и конец кругов.
import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { CalibrationScreen } from './CalibrationScreen.tsx'
import type { CalibratingState } from './calibration.ts'
import { calibrating, eegStep, step } from './calibrationFixtures.ts'
import { commandForKey } from './flow.ts'
import type { CalibrationStepView, Command } from './types.ts'

const done = { status: 'done' as const }
const circle = { round: 2, rounds_total: 4, dot_speed: 0.816 }

const paused = (over: Partial<CalibrationStepView>, eeg_task = 'attention') =>
  calibrating({
    eeg_task,
    stage: 'pause',
    current: 'eeg',
    steps: [step(done), eegStep({ stage: 'pause', ...circle, ...over })],
  })

const exhausted = (can_simplify: boolean) =>
  calibrating({
    current: 'eeg',
    can_simplify,
    steps: [
      step(done),
      eegStep({ status: 'failed', exhausted: true, reason_text: 'Все круги пройдены (4)', round: 4, rounds_total: 4 }),
    ],
  })

const send = vi.fn<(command: Command) => void>()
const view = (state: CalibratingState) => (
  <CalibrationScreen state={state} discipline="darts" config={{ url: 'http://127.0.0.1:1', token: 'abcdefgh' }} send={send} />
)
const centre = () => (document.querySelector('.calib-main') as HTMLElement).textContent ?? ''

beforeEach(() => {
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null)
})
afterEach(() => {
  send.mockClear()
  vi.restoreAllMocks()
})

describe('the pause between the rounds', () => {
  it.each([
    ['faster', 'attention', 'Ещё один круг, точка станет быстрее'],
    ['verify', 'attention', 'Проверочный круг: скорость та же'],
    ['again', 'attention', 'Ещё один круг'],
    ['verify', 'count', 'Проверочный круг'],
    ['again', 'count', 'Ещё один круг'],
    ['faster', 'count', 'Ещё один круг'],
  ] as const)('says what comes next (%s, %s)', (pause, task, title) => {
    render(view(paused({ pause }, task)))
    expect(screen.getByRole('heading', { level: 2 }).textContent).toBe(title)
    expect(screen.getByTestId('step-number').textContent).toBe('Круг 2 из 4')
    // участнику без чисел различия, обещаний и терминов
    expect(centre()).not.toMatch(/AUC|0[.,]\d|мозг|рук|альфа|лучше|получ/i)
    if (task === 'count') expect(centre()).not.toMatch(/быстр|скорост|точк/i)
  })

  it('names the interference that spoiled the round', () => {
    render(view(paused({ pause: 'disturbed', pause_reason: 'много помех: не двигайте головой' })))
    expect(screen.getByTestId('pause-lead').textContent).toBe('Много помех: не двигайте головой.')
  })

  it('goes on only by the button of the volunteer, which answers Enter', () => {
    const state = paused({ pause: 'faster' })
    render(view(state))
    const button = screen.getByRole('button', { name: 'Продолжить' })
    expect(document.activeElement).toBe(button)
    expect(send).not.toHaveBeenCalled()
    fireEvent.click(button)
    expect(send).toHaveBeenCalledWith({ action: 'calibration_begin' })
    expect(commandForKey(state, 'Enter')).toEqual({ action: 'calibration_begin' })
    expect(commandForKey(state, 'Escape')).toEqual({ action: 'back' })
  })
})

describe('a running round', () => {
  it('shows the round and the block in the list of stages', () => {
    const state = calibrating({
      current: 'eeg',
      steps: [step(done), eegStep({ status: 'running', stage: 'running', segment: 1, phase: 'rest', phase_left_s: 9, ...circle })],
    })
    render(view(state))
    expect(screen.getByTestId('step-number').textContent).toBe('Круг 2 из 4 · Шаг 1 из 4')
  })
})

describe('after the last round', () => {
  it('offers only the simplified scale while the bridge has it', () => {
    render(view(exhausted(true)))
    const button = screen.getByRole('button', { name: 'Играть по упрощённой шкале' })
    expect(document.activeElement).toBe(button)
    expect(screen.queryByRole('button', { name: 'Повторить' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Начать круги заново' })).toBeNull()
    fireEvent.click(button)
    fireEvent.click(screen.getByRole('button', { name: 'Да, разрешить' }))
    expect(send).toHaveBeenCalledWith({ action: 'calibration_simplified' })
  })

  it('offers a new series when there is nothing to fall back to', () => {
    render(view(exhausted(false)))
    expect(screen.queryByRole('button', { name: 'Играть по упрощённой шкале' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Начать круги заново' }))
    expect(send).toHaveBeenCalledWith({ action: 'calibration_retry', value: 'eeg' })
  })
})
