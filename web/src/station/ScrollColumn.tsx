import { useCallback, useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'

/** Колонка со своей прокруткой. Пока ниже есть ещё содержимое, у нижнего края лежит тень. */
export function ScrollColumn({ children, className = '' }: { children: ReactNode; className?: string }) {
  const column = useRef<HTMLDivElement>(null)
  const content = useRef<HTMLDivElement>(null)
  const [more, setMore] = useState(false)
  const update = useCallback(() => {
    const el = column.current
    if (el) setMore(el.scrollHeight - el.clientHeight - el.scrollTop > 2)
  }, [])

  useEffect(() => {
    update()
    if (typeof ResizeObserver !== 'function') return
    const observer = new ResizeObserver(update)
    if (column.current) observer.observe(column.current)
    if (content.current) observer.observe(content.current)
    return () => observer.disconnect()
  }, [update])

  return (
    <div className={`setup-col-wrap ${className}`} data-more={more || undefined}>
      <div className="setup-col" ref={column} onScroll={update}>
        <div className="setup-col-content" ref={content}>
          {children}
        </div>
      </div>
    </div>
  )
}
