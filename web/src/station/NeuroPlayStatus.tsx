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
  // одна инструкция, без двух спорящих строк: «подключена» рядом с «подключите» не показываем
  const replaced = needsHand && view.phase === 'connected'
  const extra = needsHand && !replaced && view.phase === 'stopped'
  const filtered = view.filtered === true
  const warn = needsHand || filtered || view.phase !== 'connected'
  const tone = missing || view.phase === 'stopped' ? 'bad' : warn ? 'warn' : 'good'
  return (
    <Notice tone={tone} testId="neuroplay">
      <div className="neuroplay">
        <div className="neuroplay-text">
          <b>{t.NEUROPLAY.title}</b>
          <div data-testid="neuroplay-phase">
            {replaced ? t.NEUROPLAY.instruction : (t.NEUROPLAY.phase[view.phase] ?? view.phase)}
          </div>
          {extra && <div>{t.NEUROPLAY.instruction}</div>}
          {filtered && <div>{t.NEUROPLAY.filtered}</div>}
        </div>
        {view.can_open && (
          <button type="button" className="setup-action neuroplay-open" onClick={() => openNeuroPlay(send)}>
            {t.NEUROPLAY.open}
          </button>
        )}
      </div>
    </Notice>
  )
}
