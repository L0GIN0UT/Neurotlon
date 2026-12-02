import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { activeStep } from './calibration.ts'
import { baselineStep, calibrating, step } from './calibrationFixtures.ts'
import { StationApp } from './StationApp.tsx'
import type { StateView } from './types.ts'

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
}

const task = (over: Parameters<typeof step>[0] = {}) =>
  step({
    id: 'eeg_focus',
    title: 'Калибровка ЭЭГ: задача',
    step: 'focus',
    signals: ['eeg'],
    segments_total: 1,
    ...over,
  })

const failed = (canSimplify: boolean) =>
  calibrating({
    steps: [
      step({ status: 'done' }),
      baselineStep({ status: 'done' }),
      task({ status: 'failed', reason_text: 'задача не выше покоя' }),
    ],
    current: 'eeg_focus',
    can_simplify: canSimplify,
  })

const skipped = () =>
  calibrating({
    steps: [step({ status: 'done' }), baselineStep({ status: 'done' }), task({ status: 'skipped' })],
    current: null,
    ready: true,
  })

async function show(state: StateView) {
  render(<StationApp />)
  const events = FakeEventSource.all.find((s) => s.url.includes('/api/events'))
  act(() =>
    events?.onmessage?.(
      new MessageEvent('message', {
        data: JSON.stringify({
          discipline: 'darts',
          players_needed: 1,
          status: { pending: 0, rejected: 0, online: true },
          state,
        }),
      }),
    ),
  )
  await screen.findByText('Калибровка датчиков')
}

const ALLOW = 'Играть по упрощённой шкале'

describe('simplified EEG scale', () => {
  let fetchMock: ReturnType<typeof vi.fn>
  const sent = () =>
    fetchMock.mock.calls.map((call) => JSON.parse((call[1] as RequestInit).body as string) as unknown)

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

  it('has no button until the launcher allows it', async () => {
    await show(failed(false))
    expect(screen.getByRole('button', { name: 'Повторить задачу' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: ALLOW })).toBeNull()
  })

  it('asks to confirm before sending the command', async () => {
    await show(failed(true))
    fireEvent.click(screen.getByRole('button', { name: ALLOW }))
    expect(sent()).toEqual([])
    expect(screen.getByRole('alertdialog', { name: `${ALLOW}?` })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Да, разрешить' }))
    expect(sent()).toEqual([{ action: 'calibration_simplified' }])
  })

  it('cancel and Escape close the question without leaving the calibration', async () => {
    await show(failed(true))
    fireEvent.click(screen.getByRole('button', { name: ALLOW }))
    fireEvent.click(screen.getByRole('button', { name: 'Отмена' }))
    expect(screen.queryByRole('alertdialog')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: ALLOW }))
    fireEvent.keyDown(screen.getByRole('button', { name: 'Отмена' }), { key: 'Escape' })
    expect(screen.queryByRole('alertdialog')).toBeNull()
    expect(sent()).toEqual([])
  })

  it('focuses "Отмена"; Enter there neither allows the scale nor moves on', async () => {
    await show(failed(true))
    fireEvent.click(screen.getByRole('button', { name: ALLOW }))
    const cancel = screen.getByRole('button', { name: 'Отмена' })
    expect(document.activeElement).toBe(cancel)
    fireEvent.keyDown(cancel, { key: 'Enter' })
    expect(sent()).toEqual([])
  })

  it('keeps Escape inside the question after a click on its text', async () => {
    await show(failed(true))
    fireEvent.click(screen.getByRole('button', { name: ALLOW }))
    const dialog = screen.getByRole('alertdialog')
    expect(dialog.getAttribute('tabindex')).toBe('-1')
    dialog.focus() // щелчок по тексту отдаёт фокус ближайшему фокусируемому предку
    expect(document.activeElement).toBe(dialog)
    fireEvent.keyDown(dialog, { key: 'Enter' })
    fireEvent.keyDown(dialog, { key: 'Escape' })
    expect(screen.queryByRole('alertdialog')).toBeNull()
    expect(sent()).toEqual([])
  })

  it('marks the task as skipped and lets the game start', async () => {
    await show(skipped())
    const cards = [...document.querySelectorAll('.calib-steps li')]
    expect(cards.at(-1)?.querySelector('.step-card-status')?.textContent).toBe('Пропущен')
    expect(document.body.textContent).not.toMatch(/упрощ/i) // экран может видеть участник
    expect(screen.queryByRole('button', { name: 'ЭЭГ: задача заново' })).toBeNull()
    expect(screen.getByRole('button', { name: 'ЭЭГ: покой заново' })).toBeTruthy()
    expect(document.body.textContent).not.toMatch(/мозг/i)
    fireEvent.click(screen.getByRole('button', { name: 'Дальше к игре' }))
    expect(sent()).toEqual([{ action: 'calibration_continue' }])
  })

  it('does not treat the skipped task as the active step', () => {
    expect(activeStep({ ...skipped(), current: null })?.status).not.toBe('pending')
    const pending = calibrating({
      steps: [task({ status: 'skipped' }), step({ id: 'emg' })],
      current: null,
    })
    expect(activeStep(pending)?.id).toBe('emg')
  })
})
