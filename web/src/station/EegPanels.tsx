// Центр экрана на шаге ЭЭГ: объяснение перед стартом и блоки «глаза открыты / закрыты».
// Звуков нет: что сказать участнику, читает с экрана волонтёр.
import type { ReactNode } from 'react'
import { BackButton } from './BackButton.tsx'
import { eegScene } from './calibration.ts'
import type { CalibratingState } from './calibration.ts'
import { ContactMap } from './ContactMap.tsx'
import { badBack } from './electrodes.ts'
import { Icon } from './Icon.tsx'
import * as t from './texts.ts'
import type { CalibrationStepView, Command } from './types.ts'

type Send = (command: Command) => void

function ContactWarning(): ReactNode {
  return (
    <p className="contact-warning" role="status" data-testid="contact-warning">
      <Icon name="x" />
      {t.CONTACT.warning}
    </p>
  )
}

/** Объяснение перед шагом ЭЭГ: калибровку начинает волонтёр кнопкой «Начать». */
export function IntroPanel({ state, send }: { state: CalibratingState; send: Send }) {
  const electrodes = state.electrodes
  return (
    <div className={`calib-running${electrodes ? ' calib-intro-contact' : ''}`} data-testid="calib-intro">
      <div className={`eeg-intro-row${electrodes ? ' with-contact' : ''}`}>
        <div className="eeg-intro card">
          <h2>{t.CALIB.eeg.introTitle}</h2>
          <div className="eeg-intro-text" data-testid="eeg-intro-text">
            {t.CALIB.eeg.intro.map((line) => (
              <p key={line}>{line}</p>
            ))}
          </div>
        </div>
        {electrodes && (
          <div className="eeg-contact card">
            <p className="contact-title">{t.CONTACT.title}</p>
            <ContactMap electrodes={electrodes} />
          </div>
        )}
      </div>
      <div className="calib-actions calib-actions-end">
        {electrodes && badBack(electrodes) && <ContactWarning />}
        <BackButton send={send} />
        <button
          type="button"
          className="go"
          data-primary=""
          autoFocus
          onClick={() => send({ action: 'calibration_begin' })}
        >
          {t.CALIB.eeg.begin}
        </button>
      </div>
    </div>
  )
}

/** Блоки: крупно что сказать, при открытых глазах неподвижная точка около центра. Остаток
 * блока стоит в списке этапов, а не у точки. */
export function EyesPanel({ step, send }: { step: CalibrationStepView; send: Send }) {
  const scene = eegScene(step)
  return (
    <div className="calib-running" data-testid="calib-eeg">
      <div className="phase phase-calm" data-phase={scene.phase ?? undefined}>
        <div className="calm-above" aria-live="polite" aria-atomic="true">
          <p className={`calm-word${scene.prepLeft !== null ? ' calm-say' : ''}`} data-testid="eeg-word">
            {scene.word}
          </p>
        </div>
        <div className="calm-area">
          {scene.dot ? (
            <span className="calm-dot" data-testid="calm-dot" aria-hidden />
          ) : (
            scene.prepLeft !== null && (
              <span className="calm-count" data-testid="eeg-prep">
                {scene.prepLeft}
              </span>
            )
          )}
        </div>
        <div className="calm-below">
          <p className="phase-hint">{scene.hint}</p>
          {scene.next && <p className="calm-next">{scene.next}</p>}
        </div>
      </div>
      <div className="calib-actions calib-actions-end">
        <BackButton send={send} />
      </div>
    </div>
  )
}
