import { formatPoints } from './format.ts'
import type { CSSProperties } from 'react'
import { barPercent, teamPoints, teamStyle } from './model.ts'
import type { BoardTeam, BoardTop } from './useScoreboard.ts'

export function Top({
  rows,
  side,
  team,
  max = 0,
}: {
  rows: BoardTop[]
  side: 'a' | 'b'
  team?: BoardTeam
  /** Наибольшие очки в полосе: от них считается длина шкалы. 0 — без шкалы. */
  max?: number
}) {
  return (
    <ol className={`top side-${side}`} style={teamStyle(team)}>
      {rows.map((row) => (
        <li
          key={row.rank ?? `pending-${row.number}`}
          className={['player', row.pending && 'pending', row.rank === 1 && 'leader']
            .filter(Boolean)
            .join(' ')}
          style={{ '--fill': `${barPercent(row.points, max)}%` } as CSSProperties}
        >
          <span className="place">{row.rank ?? ''}</span>
          <span className="label">{row.label}</span>
          {row.pending && <span className="flag">нужно решение</span>}
          <span className="points">{formatPoints(row.points)}</span>
        </li>
      ))}
    </ol>
  )
}

export function Versus({
  a,
  b,
  discipline,
}: {
  a: BoardTeam | undefined
  b: BoardTeam | undefined
  discipline: string
}) {
  return (
    <span className="versus">
      <b className="score-a" style={teamStyle(a)}>
        {formatPoints(teamPoints(a, discipline))}
      </b>
      <i>vs</i>
      <b className="score-b" style={teamStyle(b)}>
        {formatPoints(teamPoints(b, discipline))}
      </b>
    </span>
  )
}

const VALUE_NAMES: Record<string, string> = {
  darts: 'сумма очков',
  pong: 'выигранные матчи',
}

/** Из чего получены числа дисциплины: футбол — суммы S и G обеих команд, иначе подпись. */
export function ValueDetail({
  a,
  b,
  discipline,
}: {
  a: BoardTeam | undefined
  b: BoardTeam | undefined
  discipline: string
}) {
  if (discipline !== 'football') {
    return <span className="detail">{VALUE_NAMES[discipline] ?? ''}</span>
  }
  const parts = (team: BoardTeam | undefined) =>
    `змейка ${formatPoints(team?.football.snake ?? 0)} · ворота ${formatPoints(team?.football.goal ?? 0)}`
  return (
    <span className="detail split">
      <span style={teamStyle(a)}>{parts(a)}</span>
      <i>K</i>
      <span style={teamStyle(b)}>{parts(b)}</span>
    </span>
  )
}
