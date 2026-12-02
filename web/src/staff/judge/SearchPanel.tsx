import { useState } from 'react'
import type { FormEvent } from 'react'
import { DISCIPLINE_NAMES, SECTION_NAMES } from '../../shared/messages.ts'
import { DISCIPLINES } from '../../shared/types.ts'
import type { Discipline, Section } from '../../shared/types.ts'
import type { StaffApi, StoredResult } from '../api.ts'
import { ErrorText } from '../ui.tsx'
import { useAction } from '../hooks.ts'
import { ResultEditor } from './ResultEditor.tsx'
import { TechnicalWinPanel } from './TechnicalWinPanel.tsx'

interface Props {
  api: StaffApi
  /** Лимит очков за секцию по дисциплинам. */
  limits?: Partial<Record<Discipline, number>>
  /** Ударов по воротам по настройкам футбола. */
  goalBalls?: number | null
}

export function SearchPanel({ api, limits = {}, goalBalls = null }: Props) {
  const action = useAction()
  const [participant, setParticipant] = useState('')
  const [discipline, setDiscipline] = useState<Discipline | ''>('')
  const [section, setSection] = useState<Section | ''>('')
  const [rows, setRows] = useState<StoredResult[] | null>(null)
  const [total, setTotal] = useState(0)
  // растёт при каждой загрузке списка: формы правки берут свежие значения
  const [loaded, setLoaded] = useState(0)

  function search(event: FormEvent) {
    event.preventDefault()
    void load()
  }

  async function load() {
    const found = await action.run(() =>
      api.results({ participant: participant.trim(), discipline, section }),
    )
    if (found) {
      setRows(found.items)
      setTotal(found.total)
      setLoaded((n) => n + 1)
    }
  }

  return (
    <section className="stack">
      <form className="row card" onSubmit={search}>
        <label className="field">
          ID участника
          <input
            value={participant}
            onChange={(e) => setParticipant(e.target.value)}
            placeholder="NT07"
          />
        </label>
        <label className="field">
          Дисциплина
          <select
            value={discipline}
            onChange={(e) => setDiscipline(e.target.value as Discipline | '')}
          >
            <option value="">Любая</option>
            {DISCIPLINES.map((code) => (
              <option key={code} value={code}>
                {DISCIPLINE_NAMES[code]}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          Секция
          <select value={section} onChange={(e) => setSection(e.target.value as Section | '')}>
            <option value="">Любая</option>
            <option value="bci">{SECTION_NAMES.bci}</option>
            <option value="physical">{SECTION_NAMES.physical}</option>
          </select>
        </label>
        <button type="submit" className="primary" disabled={action.busy}>
          Найти
        </button>
      </form>
      <ErrorText error={action.error} />
      <TechnicalWinPanel
        api={api}
        onDone={() => {
          if (rows !== null) void load()
        }}
      />
      {rows && total > rows.length && (
        <p className="warning">
          Показано {rows.length} из {total}: уточните поиск.
        </p>
      )}
      {rows?.length === 0 && <p className="card">Ничего не найдено.</p>}
      {rows?.map((row) => (
        <ResultEditor
          key={`${row.id}-${loaded}`}
          api={api}
          row={row}
          maxPoints={limits[row.discipline] ?? null}
          goalBalls={goalBalls}
          onSaved={(saved) =>
            setRows((current) => current?.map((r) => (r.id === saved.id ? saved : r)) ?? null)
          }
        />
      ))}
    </section>
  )
}
