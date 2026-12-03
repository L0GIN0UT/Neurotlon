// Центр экрана на шаге ЭЭГ: объяснение перед стартом и спокойный экран блоков.
import { BackButton } from './BackButton.tsx'
import { eegIntro, eegScene } from './calibration.ts'
import type { CalibratingState } from './calibration.ts'
import { ContactMap } from './ContactMap.tsx'
import { dotMotion } from './eegDot.ts'
import { badBack } from './electrodes.ts'
import { Icon } from './Icon.tsx'
import * as t from './texts.ts'
import type { CalibrationStepView, Command } from './types.ts'
import { useCalmDot } from './useCalmDot.ts'

type Send = (command: Command) => void

/** Объяснение перед шагом ЭЭГ: калибровку начинает волонтёр кнопкой «Начать». */
export function IntroPanel({ state, send }: { state: CalibratingState; send: Send }) {
  return (
    <div className={`calib-running${state.electrodes ? ' calib-intro-contact' : ''}`} data-testid="calib-intro">
      <div className={`eeg-intro-row${state.electrodes ? ' with-contact' : ''}`}>
        <div className="eeg-intro card">
          <h2>{t.CALIB.eeg.introTitle}</h2>
          <p data-testid="eeg-intro-text">{eegIntro(state)}</p>
        </div>
        {state.electrodes && (
          <div className="eeg-contact card">
            <ContactMap electrodes={state.electrodes} />
          </div>
        )}
      </div>
      <div className="calib-actions calib-actions-end">
        {state.electrodes && badBack(state.electrodes) && (
          <p className="contact-warning" role="status" data-testid="contact-warning">
            <Icon name="x" />
            {t.CONTACT.warning}
          </p>
        )}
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

/** Блоки ЭЭГ: точка около центра, короткий текст над ней и под ней. Разметка не зависит от
 * остатка времени: таймер и номер шага стоят в списке этапов. */
export function CalmPanel({ step, state, send }: { step: CalibrationStepView; state: CalibratingState; send: Send }) {
  const scene = eegScene(state, step)
  const dot = useCalmDot(scene.moving, step.segment, dotMotion(state.dot_speed))
  return (
    <div className="calib-running" data-testid="calib-eeg">
      <div className="phase phase-calm">
        <div className="calm-above" aria-live="polite" aria-atomic="true">
          <p className="calm-word" data-testid={scene.prep ? 'eeg-prep' : undefined}>
            {scene.word}
            {scene.countFrom !== null && (
              <>
                <span className="calm-number" data-testid="count-start">
                  {scene.countFrom}
                </span>
                {scene.tail}
              </>
            )}
          </p>
        </div>
        <div className="calm-area">
          <span ref={dot} className="calm-dot" data-testid="calm-dot" aria-hidden />
        </div>
        <div className="calm-below">
          <p className="phase-hint">{scene.hint}</p>
        </div>
      </div>
      <div className="calib-actions calib-actions-end">
        <BackButton send={send} />
      </div>
    </div>
  )
}
