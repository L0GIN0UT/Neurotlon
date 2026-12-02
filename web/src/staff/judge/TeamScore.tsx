import { DISCIPLINE_NAMES } from '../../shared/messages.ts'
import { DISCIPLINES } from '../../shared/types.ts'
import type { Discipline } from '../../shared/types.ts'
import type { BoardTeam, Scoreboard } from '../../board/useScoreboard.ts'
import { ErrorText } from '../ui.tsx'

function valueText(team: BoardTeam, discipline: Discipline): string {
  const value = team.by_discipline[discipline] ?? 0
  if (discipline === 'darts') return `сумма ${value}`
  if (discipline === 'pong') return `матчей ${value}`
  return `K ${value} (змейка ${team.football.snake}, ворота ${team.football.goal})`
}

/** Командный счёт по docs/rules.md: админ видит его и до фиксации итогов. */
export function TeamScore({ board }: { board: { data?: Scoreboard; error: unknown } }) {
  const teams = [...(board.data?.teams ?? [])].sort((a, b) => a.number - b.number)
  return (
    <section className="card stack summary-score" aria-label="Командный счёт">
      <h2>Командный счёт</h2>
      <ErrorText error={board.error} />
      {board.data && (
        <p className={board.data.final ? 'hint' : 'warning'}>
          {board.data.final
            ? 'Итоги зафиксированы: очки показаны на табло.'
            : 'Предварительно: очки и победитель появятся на табло после фиксации итогов.'}
        </p>
      )}
      {board.data && teams.length === 0 && <p>Команды ещё не составлены.</p>}
      {teams.length > 0 && (
        <div className="table-wrap">
          <table className="team-score">
            <thead>
              <tr>
                <th scope="col">Команда</th>
                <th scope="col">Очки</th>
                {DISCIPLINES.map((code) => (
                  <th key={code} scope="col">
                    {DISCIPLINE_NAMES[code]}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {teams.map((team) => (
                <tr key={team.number}>
                  <th scope="row">{team.name}</th>
                  <td>
                    <strong>{team.score ?? '—'}</strong>
                  </td>
                  {DISCIPLINES.map((code) => (
                    <td key={code}>
                      {valueText(team, code)}
                      <br />
                      <small>очко: {team.discipline_points?.[code] ?? 0}</small>
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="hint">
        Победа в дисциплине даёт команде 1 очко, ничья по 1 обеим. Дисциплина без результатов очков не
        даёт.
      </p>
    </section>
  )
}
