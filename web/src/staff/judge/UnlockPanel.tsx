import { useState } from 'react'
import type { StaffApi } from '../api.ts'
import { useAction } from '../hooks.ts'
import { ConfirmDialog, ErrorText } from '../ui.tsx'

interface Props {
  api: StaffApi
  onUnlocked: () => void
}

/** Снять фиксацию: результаты снова подтверждённые, табло скрывает очки и победителя. */
export function UnlockPanel({ api, onUnlocked }: Props) {
  const action = useAction()
  const [reason, setReason] = useState('')
  const [asking, setAsking] = useState(false)

  async function unlock() {
    const done = await action.run(() => api.unlockResults(reason.trim()))
    setAsking(false)
    if (done) {
      setReason('')
      onUnlocked()
    }
  }

  return (
    <section className="card stack summary-score" aria-label="Снять фиксацию">
      <h2>Снять фиксацию итогов</h2>
      <p className="hint">Очки и победитель исчезнут с табло до новой фиксации.</p>
      <div className="row">
        <label className="field grow">
          Причина снятия фиксации (в журнал)
          <input value={reason} maxLength={200} onChange={(e) => setReason(e.target.value)} />
        </label>
        <button type="button" disabled={reason.trim() === '' || action.busy} onClick={() => setAsking(true)}>
          Снять фиксацию
        </button>
      </div>
      <ErrorText error={action.error} />
      {asking && (
        <ConfirmDialog
          title="Снять фиксацию?"
          message={<p>Табло скроет командный счёт и победителя.</p>}
          confirmLabel="Да, снять"
          busy={action.busy}
          onConfirm={() => void unlock()}
          onCancel={() => setAsking(false)}
        />
      )}
    </section>
  )
}
