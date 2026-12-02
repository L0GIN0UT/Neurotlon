import { useState } from 'react'
import type { FormEvent } from 'react'
import { SECTION_NAMES } from '../../shared/messages.ts'
import type { Section } from '../../shared/types.ts'
import { normalizeCode } from '../../tablet/participantCode.ts'
import type { StaffApi } from '../api.ts'
import { useAction } from '../hooks.ts'
import { describeResult } from '../resultPatch.ts'
import { ErrorText } from '../ui.tsx'

/** Техническая победа в понге: соперник по паре не доиграл или снят. */
export function TechnicalWinPanel({ api }: { api: StaffApi }) {
  const action = useAction()
  const [participant, setParticipant] = useState('')
  const [section, setSection] = useState<Section>('bci')
  const [reason, setReason] = useState('')
  const [done, setDone] = useState<string | null>(null)
  const code = normalizeCode(participant)

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!code) return
    setDone(null)
    const row = await action.run(() => api.technicalWin(code, section, reason.trim()))
    if (row) {
      setDone(describeResult(row))
      setReason('')
    }
  }

  return (
    <form className="card stack" aria-label="Техническая победа в понге" onSubmit={(e) => void submit(e)}>
      <h2>Техническая победа в понге</h2>
      <p className="hint">
        Когда соперник по паре не доиграл или снят. Идёт в командный счёт и личные очки; отменяется в
        правке результата победителя.
      </p>
      <div className="row">
        <label className="field">
          ID победителя
          <input value={participant} onChange={(e) => setParticipant(e.target.value)} placeholder="NT07" />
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
        <button type="submit" className="primary" disabled={!code || reason.trim() === '' || action.busy}>
          Поставить техническую победу
        </button>
      </div>
      <ErrorText error={action.error} />
      {done && <p role="status">Записано: {done}</p>}
    </form>
  )
}
