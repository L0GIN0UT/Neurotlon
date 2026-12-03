import { useEffect, useRef } from 'react'
import { dotPosition, isRing, ringTimes } from './eegDot.ts'
import type { DotVariant } from './eegDot.ts'

const RING_CLASS = 'calm-dot-ring'

/** Оживляет точку на время блока задачи. Меняет только саму точку, мимо отрисовки React: рядом
 * с ней во время записи ничего не перерисовывается. `variant: null` — точка стоит и не меняется.
 * Настройка «меньше движения» не учитывается: движение и есть задача. */
export function useCalmDot(variant: DotVariant | null, block: number | null) {
  const ref = useRef<HTMLSpanElement>(null)
  useEffect(() => {
    const dot = ref.current
    if (!dot || !variant) return
    const rings = ringTimes(variant)
    const started = performance.now()
    let frame = 0
    const draw = () => {
      const t = (performance.now() - started) / 1000
      if (variant === 'moving') {
        const { x, y } = dotPosition(t)
        dot.style.transform = `translate(${(x * 100).toFixed(3)}vh, ${(y * 100).toFixed(3)}vh)`
      }
      dot.classList.toggle(RING_CLASS, isRing(rings, t))
      frame = requestAnimationFrame(draw)
    }
    frame = requestAnimationFrame(draw)
    return () => {
      cancelAnimationFrame(frame)
      dot.style.transform = ''
      dot.classList.remove(RING_CLASS)
    }
  }, [variant, block])
  return ref
}
