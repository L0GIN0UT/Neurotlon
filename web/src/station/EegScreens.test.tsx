// Экраны калибровки ЭЭГ блоками: объяснение, отсчёты, покой, задачи и спокойный центр.
import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { CalibrationScreen } from './CalibrationScreen.tsx'
import type { CalibratingState } from './calibration.ts'
import { calibrating, eegStep, step } from './calibrationFixtures.ts'
import { ringTimes } from './eegDot.ts'
import { commandForKey } from './flow.ts'
import type { CalibrationStepView, Command } from './types.ts'

const done = { status: 'done' as const }
type Task = { eeg_task?: string; attention_dot?: string }
const MOVING: Task = { eeg_task: 'attention', attention_dot: 'moving' }
const STILL: Task = { eeg_task: 'attention', attention_dot: 'still' }
const COUNT: Task = { eeg_task: 'count', attention_dot: 'moving' }

const intro = (task: Task) =>
  calibrating({ ...task, stage: 'intro', current: 'eeg', steps: [step(done), eegStep({ stage: 'intro' })] })

const running = (task: Task, over: Partial<CalibrationStepView>) =>
  calibrating({
    ...task,
    stage: 'running',
    current: 'eeg',
    steps: [step(done), eegStep({ status: 'running', stage: 'running', phase_left_s: 15, ...over })],
  })

const prep = (task: Task, segment: number, left: number, count_start: number | null = null) =>
  running(task, { segment, phase: segment % 2 === 1 ? 'rest' : 'task', prep_left_s: left, count_start })
const rest = (task: Task, over: Partial<CalibrationStepView> = {}) =>
  running(task, { segment: 1, phase: 'rest', ...over })
const work = (task: Task, over: Partial<CalibrationStepView> = {}) =>
  running(task, { segment: 2, phase: 'task', ...over })

const send = vi.fn<(command: Command) => void>()
const view = (state: CalibratingState) => (
  <CalibrationScreen state={state} discipline="darts" config={{ url: 'http://127.0.0.1:1', token: 'abcdefgh' }} send={send} />
)

const centre = () => document.querySelector('.calib-main') as HTMLElement
const list = () => document.querySelector('.calib-steps') as HTMLElement
const dot = () => screen.getByTestId('calm-dot')
const text = () => centre().textContent ?? ''

beforeEach(() => {
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null)
})
afterEach(() => {
  send.mockClear()
  vi.useRealTimers()
  vi.restoreAllMocks()
})

const COMMON_END = 'Голову держите ровно, лицо расслаблено. Моргать можно.'

describe('the explanation before the EEG step', () => {
  it.each([
    [
      'moving dot',
      MOVING,
      'Будет четыре коротких шага, всего около минуты. Когда точка стоит — отдыхайте и спокойно смотрите на неё. Когда точка движется — следите за ней глазами, не отрываясь. ' +
        COMMON_END,
    ],
    [
      'still dot',
      STILL,
      'Будет четыре коротких шага, всего около минуты. Отдыхайте и спокойно смотрите на точку. Когда начнётся задание, точка будет иногда превращаться в кольцо — внимательно замечайте это, не отрывая взгляда. ' +
        COMMON_END,
    ],
    [
      'counting',
      COUNT,
      'Будет четыре коротких шага, всего около минуты. Когда на экране только точка — отдыхайте и смотрите на неё. Когда над точкой появится число — считайте в уме: отнимайте от него по 3, снова и снова. Например: 100, 97, 94, 91… Считайте молча, губы не двигаются. Сбились — начните снова с числа на экране.',
    ],
  ])('tells what will happen (%s)', (_name, task, expected) => {
    render(view(intro(task)))
    expect(screen.getByTestId('eeg-intro-text').textContent).toBe(expected)
    expect(screen.queryByTestId('eeg-timer')).toBeNull()
    expect(screen.queryByTestId('big-digit')).toBeNull()
    expect(document.body.textContent).not.toMatch(/мозг|рук|альфа/i)
  })

  it('starts only by the button, which is focused and answers Enter', () => {
    render(view(intro(MOVING)))
    const button = screen.getByRole('button', { name: 'Начать' })
    expect(document.activeElement).toBe(button)
    expect(send).not.toHaveBeenCalled()
    fireEvent.click(button)
    expect(send).toHaveBeenCalledWith({ action: 'calibration_begin' })
    expect(commandForKey(intro(MOVING), 'Enter')).toEqual({ action: 'calibration_begin' })
    expect(commandForKey(intro(MOVING), 'Escape')).toEqual({ action: 'back' })
    expect(commandForKey(rest(MOVING), 'Enter')).toBeNull()
  })
})

describe('the countdown of a block', () => {
  it.each([
    ['rest', prep(MOVING, 1, 2.4), 'Сейчас: отдых · 3'],
    ['moving task', prep(MOVING, 2, 3), 'Сейчас: следите за точкой · 3'],
    ['still task', prep(STILL, 4, 1.2), 'Сейчас: замечайте кольцо · 2'],
    ['counting task', prep(COUNT, 2, 3, 100), 'Сейчас: считайте от 100 · 3'],
    ['second counting task', prep(COUNT, 4, 0.2, 92), 'Сейчас: считайте от 92 · 1'],
    ['rest before the second task', prep(COUNT, 3, 3, 92), 'Сейчас: отдых · 3'],
  ])('says what comes next (%s)', (_name, state, expected) => {
    render(view(state))
    expect(screen.getByTestId('eeg-prep').textContent).toBe(expected)
    expect(screen.getByTestId('eeg-prep').closest('[aria-live]')?.getAttribute('aria-live')).toBe('polite')
    expect(screen.queryByTestId('count-start')).toBeNull()
    expect(screen.queryByTestId('countdown')).toBeNull()
  })

  it('numbers the block in the step list only', () => {
    render(view(prep(MOVING, 3, 2)))
    expect(screen.getByTestId('step-number').textContent).toBe('Шаг 3 из 4')
    expect(list().contains(screen.getByTestId('step-number'))).toBe(true)
    expect(text()).not.toMatch(/Шаг/)
  })

  it('waits quietly until the bridge says which block is running', () => {
    render(view(running(MOVING, { segment: null, phase: null, phase_left_s: null })))
    expect(text()).toContain('Приготовьтесь')
    expect(screen.queryByTestId('step-number')).toBeNull()
  })
})

describe('rest and task', () => {
  it.each([MOVING, STILL, COUNT])('rests with the dot (%o)', (task) => {
    render(view(rest(task)))
    expect(text()).toContain('Отдыхайте и смотрите на точку')
    expect(text()).toContain('Лицо расслаблено')
    expect(dot().className).toBe('calm-dot')
  })

  it.each([
    [MOVING, 'Следите за точкой глазами', 'Голова неподвижна'],
    [STILL, 'Замечайте, когда точка станет кольцом', 'Смотрите в центр'],
    [COUNT, 'Отнимайте по 3 в уме', 'Молча, губы не двигаются'],
  ])('names the task (%o)', (task, word, hint) => {
    render(view(work(task, { count_start: task === COUNT ? 100 : null })))
    expect(text()).toContain(word)
    expect(text()).toContain(hint)
  })

  it('shows the number to count from above the dot, only in the counting task', () => {
    const { rerender } = render(view(work(COUNT, { count_start: 100 })))
    const number = screen.getByTestId('count-start')
    expect(number.textContent).toBe('100')
    expect(number.compareDocumentPosition(dot()) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    rerender(view(rest(COUNT, { count_start: 100 })))
    expect(screen.queryByTestId('count-start')).toBeNull()
    rerender(view(work(MOVING)))
    expect(screen.queryByTestId('count-start')).toBeNull()
  })

  it('shows the seconds left in the step list', () => {
    render(view(work(MOVING, { phase_left_s: 7.2 })))
    expect(list().contains(screen.getByTestId('countdown'))).toBe(true)
    expect(screen.getByTestId('countdown').textContent).toBe('8с')
    expect(centre().querySelector('.phase-count, .segments, .ring, .big-digit')).toBeNull()
  })

  it.each([
    ['rest', rest(MOVING, { phase_left_s: 14 }), rest(MOVING, { phase_left_s: 2, progress: 0.4 })],
    ['moving task', work(MOVING, { phase_left_s: 14 }), work(MOVING, { phase_left_s: 3, progress: 0.9 })],
    ['counting task', work(COUNT, { phase_left_s: 14, count_start: 100 }), work(COUNT, { phase_left_s: 1, count_start: 100 })],
  ])('redraws nothing in the centre while the block goes (%s)', async (_name, before, after) => {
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
})

describe('the dot itself', () => {
  const frames = (seconds: number) => act(() => void vi.advanceTimersByTime(seconds * 1000))
  const animate = () => {
    vi.useFakeTimers({ toFake: ['requestAnimationFrame', 'cancelAnimationFrame', 'performance'] })
    vi.spyOn(Math, 'random').mockReturnValue(0)
  }

  it('moves in the moving task and returns to the centre for the rest', () => {
    animate()
    const { rerender } = render(view(work(MOVING)))
    expect(dot().style.transform).toBe('')
    frames(5)
    const first = dot().style.transform
    expect(first).toMatch(/^translate\(-?[\d.]+vh, -?[\d.]+vh\)$/)
    frames(1)
    expect(dot().style.transform).not.toBe(first)
    rerender(view(rest(MOVING, { segment: 3 })))
    expect(dot().style.transform).toBe('')
    frames(5)
    expect(dot().style.transform).toBe('')
  })

  it.each([
    ['moving', MOVING],
    ['still', STILL],
  ] as const)('turns into a ring on schedule (%s)', (variant, task) => {
    animate()
    render(view(work(task)))
    const [ring] = ringTimes(variant, () => 0)
    frames(ring!.at - 0.2)
    expect(dot().classList.contains('calm-dot-ring')).toBe(false)
    frames(0.35)
    expect(dot().classList.contains('calm-dot-ring')).toBe(true)
    frames(ring!.s)
    expect(dot().classList.contains('calm-dot-ring')).toBe(false)
    if (variant === 'still') expect(dot().style.transform).toBe('')
  })

  it.each([
    ['rest', rest(STILL)],
    ['countdown', prep(MOVING, 2, 2)],
    ['counting', work(COUNT, { count_start: 100 })],
  ])('never moves or changes outside the attention task (%s)', (_name, state) => {
    animate()
    render(view(state))
    for (let second = 0; second < 15; second += 0.25) {
      frames(0.25)
      expect(dot().className).toBe('calm-dot')
      expect(dot().style.transform).toBe('')
    }
  })

  it('keeps moving when the system asks for less motion: it is the task', () => {
    animate()
    vi.stubGlobal('matchMedia', () => ({ matches: true, addEventListener: () => {}, removeEventListener: () => {} }))
    render(view(work(MOVING)))
    frames(5)
    expect(dot().style.transform).not.toBe('')
    vi.unstubAllGlobals()
  })
})

describe('after the blocks', () => {
  const failed = (over: Partial<CalibratingState> = {}) =>
    calibrating({
      ...MOVING,
      current: 'eeg',
      steps: [step(done), eegStep({ status: 'failed', reason_text: 'нет разницы между покоем и задачей' })],
      ...over,
    })

  it('shows the reason and repeats all blocks', () => {
    render(view(failed()))
    expect(screen.getByRole('alert').textContent).toContain('нет разницы между покоем и задачей')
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

  it.each([
    [MOVING, 'Сосредоточьтесь: линия ЭЭГ растёт'],
    [COUNT, 'Снова молча считайте: линия ЭЭГ растёт'],
  ])('checks the signal and redoes the EEG as one step (%o)', (task, tip) => {
    vi.stubGlobal('EventSource', class {
      close() {}
    })
    render(view(calibrating({ ...task, ready: true, current: null, steps: [step(done), eegStep(done)] })))
    expect(screen.getByText(tip)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Перекалибровать ЭЭГ' }))
    expect(send).toHaveBeenCalledWith({ action: 'calibration_retry', value: 'eeg' })
    vi.unstubAllGlobals()
  })
})
