import { useEffect, useRef } from 'react'
import type { RefObject } from 'react'
import { dotPosition, RETURN_S, returnPosition } from './eegDot.ts'
import type { DotSpeed } from './eegDot.ts'

type Offset = { x: number; y: number }

/** Каждый кадр ставит точку в `at(секунды с начала)`, пока не прошло `duration` секунд; в `last`
 * остаётся последнее положение. Возвращает отмену. */
function animate(dot: HTMLElement, last: RefObject<Offset>, at: (t: number) => Offset, duration = Infinity) {
  const started = performance.now()
  let frame = 0
  const draw = () => {
    const t = (performance.now() - started) / 1000
    last.current = at(t)
    const { x, y } = last.current
    // в центре смещения нет совсем
    dot.style.transform = x || y ? `translate(${(x * 100).toFixed(3)}vh, ${(y * 100).toFixed(3)}vh)` : ''
    if (t < duration) frame = requestAnimationFrame(draw)
  }
  frame = requestAnimationFrame(draw)
  return () => cancelAnimationFrame(frame)
}

/** Двигает точку на время блока задачи, а после него плавно возвращает в центр. Меняет только
 * саму точку, мимо отрисовки React: рядом с ней во время записи ничего не перерисовывается.
 * Настройка «меньше движения» не учитывается: движение и есть задача. */
export function useCalmDot(moving: boolean, block: number | null, speed: DotSpeed) {
  const ref = useRef<HTMLSpanElement>(null)
  const last = useRef<Offset>({ x: 0, y: 0 })
  useEffect(() => {
    if (!ref.current || !moving) return
    return animate(ref.current, last, (t) => dotPosition(t, speed))
  }, [moving, block, speed])
  // не зависит от номера блока: он меняется во время отсчёта и не должен начинать возврат заново
  useEffect(() => {
    const from = last.current
    if (!ref.current || moving || (from.x === 0 && from.y === 0)) return
    return animate(ref.current, last, (t) => returnPosition(from, t), RETURN_S)
  }, [moving])
  return ref
}
