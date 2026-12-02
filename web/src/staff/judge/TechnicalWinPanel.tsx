import { useState } from 'react'
import type { FormEvent } from 'react'
import { SECTION_NAMES } from '../../shared/messages.ts'
import type { Section } from '../../shared/types.ts'
import { normalizeCode } from '../../tablet/participantCode.ts'
import type { StaffApi, TeamsPayload } from '../api.ts'
import { useAction, useLoader } from '../hooks.ts'
import { describeResult } from '../resultPatch.ts'
import { ConfirmDialog, ErrorText } from '../ui.tsx'

/** Соперник по паре: игрок другой команды с тем же номером (решение 33). */
function opponentOf(payload: TeamsPayload | undefined, code: string): string | null {
  const teams = payload?.teams ?? []
  const own = teams.find((t) => t.members.some((m) => m.code === code))
  const me = own?.members.find((m) => m.code === code)
  if (!own || !me) return null
  const other = teams
    .filter((t) => t !== own)
    .flatMap((t) => t.members)
    .find((m) => m.number_in_team === me.number_in_team)
  if (!other) return null
  return other.display_name ? `${other.display_name} (${other.code})` : other.code
}

interface Props {
  api: StaffApi
  /** Вызывается после записи: список результатов устарел. */
  onDone?: () => void
}

/** Техническая победа в понге: соперник по паре не доиграл или снят. */
export function TechnicalWinPanel({ api, onDone }: Props) {
  const action = useAction()
  const teams = useLoader(() => api.teams())
  const [participant, setParticipant] = useState('')
  const [section, setSection] = useState<Section>('bci')
  const [reason, setReason] = useState('')
  const [asking, setAsking] = useState(false)
  const [done, setDone] = useState<string | null>(null)
  const code = normalizeCode(participant)
  const opponent = code ? opponentOf(teams.data, code) : null
  const pairText = opponent ?? 'не найден в составах команд'

  function ask(event: FormEvent) {
    event.preventDefault()
    if (!code) return
    setDone(null)
    teams.reload()
    setAsking(true)
  }

  async function record() {
    if (!code) return
    const row = await action.run(() => api.technicalWin(code, section, reason.trim()))
    setAsking(false)
    if (row) {
      setDone(describeResult(row))
      setReason('')
      onDone?.()
    }
  }

  return (
    <>
      <form className="card stack" aria-label="Техническая победа в понге" onSubmit={ask}>
        <h2>Техническая победа в понге</h2>
        <p className="hint">
          Когда соперник по паре не доиграл или снят. Идёт в командный счёт и личные очки; отменяется
          в правке результата победителя.
        </p>
        <div className="row">
          <label className="field">
            ID победителя
            <input
              value={participant}
              onChange={(e) => setParticipant(e.target.value)}
              placeholder="NT07"
            />
          </label>
          <label className="field">
            Часть
            <select value={section} onChange={(e) => setSection(e.target.value as Section)}>
              <option value="bci">{SECTION_NAMES.bci}</option>
              <option value="physical">{SECTION_NAMES.physical}</option>
            </select>
          </label>
          <label className="field grow">
            Причина технической победы (в журнал)
            <input value={reason} maxLength={200} onChange={(e) => setReason(e.target.value)} />
          </label>
          <button
            type="submit"
            className="primary"
            disabled={!code || reason.trim() === '' || action.busy}
          >
            Поставить техническую победу
          </button>
        </div>
        {code && <p className="hint">Соперник по паре: {pairText}</p>}
        <ErrorText error={action.error ?? teams.error} />
        {done && <p role="status">Записано: {done}</p>}
      </form>
      {asking && (
        <ConfirmDialog
          title="Поставить техническую победу?"
          message={
            <p>
              Победитель {code}, часть «{SECTION_NAMES[section]}». Соперник по паре: {pairText}.
              Победа пойдёт в командный и личный зачёт.
            </p>
          }
          confirmLabel="Да, поставить"
          busy={action.busy}
          onConfirm={() => void record()}
          onCancel={() => setAsking(false)}
        />
      )}
    </>
  )
}
