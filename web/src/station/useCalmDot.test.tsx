import { act, render } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useCalmDot } from './useCalmDot.ts'

function Dot({ moving, block }: { moving: boolean; block: number }) {
  return <span ref={useCalmDot(moving, block, 'fast')} data-testid="dot" />
}

const offset = (element: HTMLElement) => {
  const found = /translate\((-?[\d.]+)vh, (-?[\d.]+)vh\)/.exec(element.style.transform)
  return found ? Math.hypot(Number(found[1]), Number(found[2])) : 0
}
const wait = (ms: number) => act(() => void vi.advanceTimersByTime(ms))

describe('the dot after a task block', () => {
  beforeEach(() => void vi.useFakeTimers({ toFake: ['requestAnimationFrame', 'cancelAnimationFrame', 'performance'] }))
  afterEach(() => void vi.useRealTimers())

  it('glides to the centre from where it stopped, also when the block number changes on the way', () => {
    const view = render(<Dot moving block={2} />)
    const dot = view.getByTestId('dot')
    wait(5000)
    const stopped = offset(dot)
    expect(stopped).toBeGreaterThan(2)
    view.rerender(<Dot moving={false} block={2} />)
    expect(offset(dot)).toBeCloseTo(stopped, 6)
    wait(450)
    expect(offset(dot)).toBeGreaterThan(stopped * 0.2)
    expect(offset(dot)).toBeLessThan(stopped * 0.8)
    view.rerender(<Dot moving={false} block={3} />)
    wait(550)
    expect(offset(dot)).toBe(0)
  })

  it('stays in the centre when it never moved', () => {
    const view = render(<Dot moving={false} block={1} />)
    wait(500)
    expect(view.getByTestId('dot').style.transform).toBe('')
  })
})
