import { useEffect, useRef } from 'react'
import { dotPosition } from './eegDot.ts'
import type { DotSpeed } from './eegDot.ts'

/** Двигает точку на время блока задачи. Меняет только саму точку, мимо отрисовки React: рядом
 * с ней во время записи ничего не перерисовывается. `moving: false` — точка стоит в центре.
 * Настройка «меньше движения» не учитывается: движение и есть задача. */
export function useCalmDot(moving: boolean, block: number | null, speed: DotSpeed) {
  const ref = useRef<HTMLSpanElement>(null)
  useEffect(() => {
    const dot = ref.current
    if (!dot || !moving) return
    const started = performance.now()
    let frame = 0
    const draw = () => {
      const { x, y } = dotPosition((performance.now() - started) / 1000, speed)
      dot.style.transform = `translate(${(x * 100).toFixed(3)}vh, ${(y * 100).toFixed(3)}vh)`
      frame = requestAnimationFrame(draw)
    }
    frame = requestAnimationFrame(draw)
    return () => {
      cancelAnimationFrame(frame)
      dot.style.transform = ''
    }
  }, [moving, block, speed])
  return ref
}
