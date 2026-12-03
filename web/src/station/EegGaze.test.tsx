import { render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { CalibrationScreen } from './CalibrationScreen.tsx'
import type { CalibratingState } from './calibration.ts'
import { baselineStep, calibrating, step } from './calibrationFixtures.ts'

const done = { status: 'done' as const }
const task = (over: Parameters<typeof step>[0] = {}) =>
  step({ id: 'eeg_focus', title: 'Калибровка ЭЭГ: задача', step: 'focus', signals: ['eeg'], segments_total: 1, ...over })

const view = (state: CalibratingState) => (
  <CalibrationScreen
    state={state}
    discipline="darts"
    config={{ url: 'http://127.0.0.1:1', token: 'abcdefgh' }}
    send={vi.fn()}
  />
)

const centre = () => document.querySelector('.calib-main') as HTMLElement
const list = () => document.querySelector('.calib-steps') as HTMLElement

const rest = (progress: number, left: number) =>
  calibrating({
    current: 'eeg',
    steps: [step(done), baselineStep({ status: 'running', progress, phase_left_s: left }), task()],
  })
const restCountdown = (left: number) =>
  calibrating({
    stage: 'countdown',
    current: 'eeg',
    steps: [step(done), baselineStep({ countdown_s: left, stage: 'countdown' }), task()],
  })
const focus = (progress: number, left: number, eeg_task = 'count') =>
  calibrating({
    eeg_task,
    current: 'eeg_focus',
    steps: [step(done), baselineStep(done), task({ status: 'running', progress, phase_left_s: left })],
  })

describe('EEG steps keep the gaze area still', () => {
  beforeEach(() => {
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null)
  })
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it.each([
    ['rest', rest(0.1, 18), rest(0.6, 8)],
    ['rest countdown', restCountdown(5), restCountdown(1)],
    ['counting task', focus(0.1, 18), focus(0.9, 2)],
    ['gaze task', focus(0.1, 18, 'gaze'), focus(0.9, 2, 'gaze')],
    ['countdown into rest', restCountdown(1), rest(0, 20)],
  ])('changes nothing in the centre while the time goes (%s)', async (_name, before, after) => {
    const { rerender } = render(view(before))
    const html = centre().innerHTML
    const mutations: MutationRecord[] = []
    const observer = new MutationObserver((records) => mutations.push(...records))
    observer.observe(centre(), { subtree: true, childList: true, attributes: true, characterData: true })
    rerender(view(after))
    await Promise.resolve()
    mutations.push(...observer.takeRecords())
    observer.disconnect()
    expect(mutations).toHaveLength(0)
    expect(centre().innerHTML).toBe(html)
  })

  it('shows the seconds left and the progress in the step list', () => {
    render(view(rest(0.5, 10)))
    expect(list().contains(screen.getByTestId('countdown'))).toBe(true)
    expect(screen.getByTestId('countdown').textContent).toBe('10с')
    expect(screen.getByTestId('eeg-timer').textContent).toContain('Осталось')
    expect(list().querySelector('.step-card-active .ring-running')).toBeTruthy()
    expect(centre().querySelector('.phase-count, .segments, .ring, .big-digit')).toBeNull()
  })

  it('counts down to the start in the step list and announces it politely', () => {
    render(view(restCountdown(4)))
    const digit = screen.getByTestId('big-digit')
    expect(list().contains(digit)).toBe(true)
    expect(digit.textContent).toBe('4')
    expect(digit.closest('[aria-live]')?.getAttribute('aria-live')).toBe('polite')
    expect(screen.getByTestId('eeg-timer').textContent).toContain('До начала')
    expect(centre().textContent).not.toMatch(/\d с/)
    expect(centre().querySelector('.baseline-dot')).toBeTruthy()
    expect(list().contains(screen.getByTestId('step-number'))).toBe(true)
    expect(list().contains(screen.getByTestId('next-step'))).toBe(true)
  })

  it('has no timer in the list for the muscle step', () => {
    render(view(calibrating({ steps: [step({ status: 'running', phase: 'tense', phase_left_s: 3 })] })))
    expect(screen.queryByTestId('eeg-timer')).toBeNull()
    expect(centre().contains(screen.getByTestId('countdown'))).toBe(true)
  })
})
