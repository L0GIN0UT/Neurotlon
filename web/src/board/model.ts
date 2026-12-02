import type { CSSProperties } from 'react'
import { DISCIPLINE_NAMES } from '../shared/messages.ts'
import type { Discipline } from '../shared/types.ts'
import type { BoardTeam, Scoreboard } from './useScoreboard.ts'

/** Порядок полос на табло и строк в оверлее. */
export const BOARD_DISCIPLINES = ['darts', 'football', 'pong'] as const

/** Команды A и B: первые две по номеру (команды делятся на пары по номерам). */
export function duelTeams(board: Scoreboard | null): [BoardTeam | undefined, BoardTeam | undefined] {
  const sorted = [...(board?.teams ?? [])].sort((a, b) => a.number - b.number)
  return [sorted[0], sorted[1]]
}

export function teamPoints(team: BoardTeam | undefined, discipline: string): number {
  return team?.by_discipline[discipline] ?? 0
}

export function disciplineName(code: string): string {
  return DISCIPLINE_NAMES[code as Discipline] ?? code
}

export function teamStyle(team: BoardTeam | undefined): CSSProperties {
  return { '--team': team?.color ?? '#ffffff' } as CSSProperties
}

/** Самые большие очки игрока в полосе дисциплины (обе команды): длина шкалы лидера = 100 %. */
export function bandMax(a: BoardTeam | undefined, b: BoardTeam | undefined, discipline: string): number {
  const rows = [...(a?.top[discipline] ?? []), ...(b?.top[discipline] ?? [])]
  return Math.max(0, ...rows.map((row) => row.points))
}

/** Доля шкалы игрока в процентах, 0..100. */
export function barPercent(points: number, max: number): number {
  if (max <= 0 || points <= 0) return 0
  return Math.min(100, Math.round((points / max) * 100))
}

/** Командный счёт для шапки: прочерк, пока итоги не зафиксированы; команды нет — 0. */
export function scoreText(team: BoardTeam | undefined): string {
  if (team === undefined) return '0'
  return team.score === null ? '—' : String(team.score)
}

export const NOT_FINAL_TEXT = 'Итоги не зафиксированы'
