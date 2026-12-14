import { cleanup, render } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { calibrating, step } from './calibrationFixtures.ts'
import type { CalibratingState } from './calibration.ts'
import { CalibrationScreen } from './CalibrationScreen.tsx'
import type { CalibrationStepView } from './types.ts'

const config = { url: 'http://core', token: 't' }
const screen = (state: CalibratingState) => (
  <CalibrationScreen state={state} discipline="darts" config={config} send={vi.fn()} />
)
const running = (progress: number): CalibrationStepView =>
  step({ status: 'running', stage: 'running', phase: 'relax', phase_left_s: 3, progress })
const fills = () =>
  [...document.querySelectorAll<HTMLElement>('.segment i')].map((segment) => segment.style.transform)
const ringOffset = () =>
  Number(document.querySelector('.ring-value')?.getAttribute('stroke-dashoffset'))

describe('repeated calibration', () => {
  afterEach(cleanup)

  it.each([
    ['success', step({ status: 'done', stage: 'done', progress: 1 })],
    ['failure', step({ status: 'failed', stage: 'failed', progress: 0.6, reason_text: 'Слабо' })],
  ])('starts the bar and the ring from zero after %s', (_name, finished) => {
    const view = render(screen(calibrating({ steps: [running(0.6)] })))
    view.rerender(screen(calibrating({ steps: [finished] })))
    view.rerender(screen(calibrating({ steps: [step({ stage: 'countdown', countdown_s: 5 })], stage: 'countdown' })))
    view.rerender(screen(calibrating({ steps: [running(0)] })))

    expect(fills()).toEqual(['scaleX(0)', 'scaleX(0)', 'scaleX(0)', 'scaleX(0)'])
    expect(ringOffset()).toBeCloseTo(2 * Math.PI * 9)
  })
})
