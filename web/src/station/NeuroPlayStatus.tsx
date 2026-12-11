// Программа повязки: что с ней сейчас и кнопка «Открыть NeuroPlayPro».
import { openNeuroPlay } from './flow.ts'
import { Notice } from './Notice.tsx'
import * as t from './texts.ts'
import type { Command, NeuroPlayView } from './types.ts'

export function NeuroPlayStatus({
  view,
  send,
  noStream = false,
}: {
  view: NeuroPlayView
  send: (command: Command) => void
  /** Потока ЭЭГ не видно: показать, что сделать в программе. */
  noStream?: boolean
}) {
  const missing = view.phase === 'not_installed'
  const needsHand = noStream && !missing && view.phase !== 'starting'
  const tone = missing || view.phase === 'stopped' ? 'bad' : needsHand || view.phase !== 'connected' ? 'warn' : 'good'
  return (
    <Notice tone={tone} testId="neuroplay">
      <b>{t.NEUROPLAY.title}</b>
      <div data-testid="neuroplay-phase">{t.NEUROPLAY.phase[view.phase] ?? view.phase}</div>
      {needsHand && <div className="notice-sub">{t.NEUROPLAY.noStream}</div>}
      {view.can_open && (
        <button type="button" className="setup-action neuroplay-open" onClick={() => openNeuroPlay(send)}>
          {t.NEUROPLAY.open}
        </button>
      )}
    </Notice>
  )
}
