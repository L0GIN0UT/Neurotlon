import { useMemo, useState } from 'react'
import type { BridgeConfig } from './bridge.ts'
import {
  activeStep,
  calibrationStage,
  checkTips,
  countdownDigit,
  countdownTitle,
  DEFAULT_REACH_FORCE,
  eegPrompt,
  eegTask,
  failedSignals,
  forceText,
  isEegStep,
  isPong,
  livePhase,
  nextTaskHint,
  partOf,
  phaseHint,
  phaseWord,
  secondsLeft,
  segmentFills,
  sensorName,
  sensorStateText,
  sensorText,
  sensorTone,
  statusText,
  stepNumber,
  stepSubtitle,
  stepTitle,
  strikeText,
  trackLabel,
  trackNamesFor,
  trackSignals,
} from './calibration.ts'
import type { CalibratingState, EegTask } from './calibration.ts'
import { Chip } from './Frame.tsx'
import { Icon } from './Icon.tsx'
import { playerName } from './model.ts'
import { SignalChart } from './SignalChart.tsx'
import * as t from './texts.ts'
import type { CalibrationStepView, CandidateView, Command } from './types.ts'
import { useSignalStream } from './useSignalStream.ts'

type Send = (command: Command) => void

const RING = 2 * Math.PI * 9

/** Кольцо прогресса шага: идёт, готово (галочка) или сбой (крест). */
function StepRing({ step }: { step: CalibrationStepView }) {
  if (step.status === 'done') {
    return (
      <span className="ring ring-done" aria-hidden>
        <Icon name="check" />
      </span>
    )
  }
  if (step.status === 'skipped') {
    return <span className="ring ring-skipped" aria-hidden />
  }
  if (step.status === 'failed') {
    return (
      <span className="ring ring-failed" aria-hidden>
        <Icon name="x" />
      </span>
    )
  }
  const progress = step.status === 'running' ? Math.min(1, Math.max(0, step.progress)) : 0
  return (
    <span className={`ring ring-${step.status}`} aria-hidden>
      <svg viewBox="0 0 24 24">
        <circle className="ring-track" cx="12" cy="12" r="9" />
        <circle
          className="ring-value"
          cx="12"
          cy="12"
          r="9"
          strokeDasharray={RING}
          strokeDashoffset={RING * (1 - progress)}
        />
      </svg>
    </span>
  )
}

/** Всё, что меняется во время шага ЭЭГ: отсчёт до начала и остаток записи. Живёт в списке
 * этапов, а не у точки взгляда: рядом с ней во время записи ничего не перерисовывается. */
function EegTimer({ step, state }: { step: CalibrationStepView; state: CalibratingState }) {
  const starting = calibrationStage(state) === 'countdown'
  const digit = countdownDigit(state)
  return (
    <div className="eeg-timer" data-testid="eeg-timer">
      <StepNumber step={step} state={state} />
      {starting ? (
        <div className="eeg-timer-row">
          <span className="eeg-timer-label">{t.CALIB.untilStart}</span>
          <div className="eeg-timer-digit" aria-live="polite" aria-atomic="true" aria-label={t.CALIB.countdownLabel}>
            {digit !== null && <span data-testid="big-digit">{digit}</span>}
          </div>
        </div>
      ) : (
        secondsLeft(step) !== null && (
          <div className="eeg-timer-row">
            <span className="eeg-timer-label">{t.CALIB.timeLeft}</span>
            <Countdown step={step} />
          </div>
        )
      )}
      <NextStep step={step} state={state} />
    </div>
  )
}

function StepCard({
  step,
  active,
  state,
  send,
}: {
  step: CalibrationStepView
  active: boolean
  state: CalibratingState
  send: Send
}) {
  const stage = calibrationStage(state)
  const timed =
    active && isEegStep(step) && step.status !== 'failed' && state.link !== 'lost' && (stage === 'countdown' || stage === 'running')
  return (
    <li
      className={`step-card step-card-${step.status}${active ? ' step-card-active' : ''}`}
      aria-current={active ? 'step' : undefined}
      data-status={step.status}
    >
      <StepRing step={step} />
      <div className="step-card-text">
        <strong>{stepTitle(step)}</strong>
        <span className="step-card-status">{statusText(step)}</span>
      </div>
      {step.status === 'failed' && (
        <button
          type="button"
          className="mini-button"
          onClick={() => send({ action: 'calibration_retry', value: step.id })}
        >
          {t.CALIB.retry}
        </button>
      )}
      {timed && <EegTimer step={step} state={state} />}
    </li>
  )
}

/** Полоса из сегментов шага; цвет сегмента — напряжение или расслабление. */
function SegmentBar({ step }: { step: CalibrationStepView }) {
  return (
    <div className="segments" aria-hidden>
      {segmentFills(step).map((segment, i) => (
        <span key={i} className={`segment segment-${segment.tone}${segment.current ? ' segment-current' : ''}`}>
          <i style={{ transform: `scaleX(${segment.fill})` }} />
        </span>
      ))}
    </div>
  )
}

function Countdown({ step }: { step: CalibrationStepView }) {
  const left = secondsLeft(step)
  if (left === null) return null
  return (
    <div className="phase-count" data-testid="countdown">
      <span>{left}</span>
      <small>{t.CALIB.secondsShort}</small>
    </div>
  )
}

function PlayerLane({
  player,
  index,
  signal,
  state,
  step,
}: {
  player: CandidateView | undefined
  index: number
  signal: string
  state: CalibratingState
  step: CalibrationStepView
}) {
  const sensor = state.sensors.find((s) => s.signal === signal)
  const part = partOf(step, signal)
  return (
    <div className="pong-lane card">
      <span className="pong-lane-side">
        {t.CALIB.player(index + 1)} · {t.CALIB.playerSide[index]}
      </span>
      <strong>{player ? playerName(player) : t.CALIB.trackNames[signal]}</strong>
      {sensor && (
        <Chip tone={sensorTone(sensor)} icon="dot">
          {sensorText(sensor)}
        </Chip>
      )}
      {part.status === 'done' && <span className="pong-lane-result good">{t.CALIB.statusDone}</span>}
      {part.status === 'failed' && (
        <span className="pong-lane-result bad">{part.reason_text?.trim() || t.CALIB.failedDefault}</span>
      )}
    </div>
  )
}

/** Куда смотреть на шаге ЭЭГ: точка покоя или задачи, при прицеливании — мишень. */
function Fixation({ step, task }: { step: CalibrationStepView; task: EegTask }) {
  if (step.step !== 'focus' || task !== 'gaze') return <span className="baseline-dot" aria-hidden />
  return (
    <svg className="gaze-target" viewBox="0 0 100 100" aria-hidden data-testid="gaze-target">
      {[48, 36, 24, 12].map((r) => (
        <circle key={r} cx="50" cy="50" r={r} />
      ))}
      <circle className="gaze-bull" cx="50" cy="50" r="4" />
    </svg>
  )
}

function StepNumber({ step, state }: { step: CalibrationStepView; state: CalibratingState }) {
  return (
    <p className="step-number" data-testid="step-number">
      {stepNumber(state, step)}
    </p>
  )
}

function NextStep({ step, state }: { step: CalibrationStepView; state: CalibratingState }) {
  const next = nextTaskHint(state, step)
  if (!next) return null
  return (
    <p className="next-step" data-testid="next-step">
      {next}
    </p>
  )
}

/** Шаг ЭЭГ (отсчёт и запись): неподвижная точка взгляда и короткий неизменный текст.
 * Разметка не зависит от времени: таймер и прогресс стоят в списке этапов. */
function GazePanel({ step, state, send }: { step: CalibrationStepView; state: CalibratingState; send: Send }) {
  const task = eegTask(state)
  const prompt = eegPrompt(step, task)
  const focus = step.step === 'focus'
  return (
    <div className="calib-running" data-testid="calib-gaze">
      <div className={`phase phase-gaze phase-${focus ? 'focus' : 'baseline'}`}>
        <div className="gaze-above">
          {focus && <p className="task-title">{t.CALIB.focus[task].title}</p>}
          <div aria-live="polite" aria-atomic="true">
            <p className="phase-word phase-word-baseline">{prompt.word}</p>
          </div>
        </div>
        <div className="gaze-point">
          <Fixation step={step} task={task} />
        </div>
        <div className="gaze-below">
          <p className="phase-hint">{prompt.hint}</p>
        </div>
      </div>
      <div className="calib-actions calib-actions-end">
        <BackButton send={send} />
      </div>
    </div>
  )
}

/** Центр экрана, пока идёт шаг ЭМГ: что делать участнику и сколько осталось. */
function StepPanel({ step, state }: { step: CalibrationStepView; state: CalibratingState }) {
  const mood = livePhase(step) ?? 'wait'
  return (
    <div className={`phase phase-${mood}`}>
      <p className="phase-step">{stepTitle(step)}</p>
      <div className="phase-live" aria-live="polite" aria-atomic="true">
        <p className="phase-word">{phaseWord(step)}</p>
      </div>
      <p className="phase-hint">{phaseHint(step)}</p>
      <Countdown step={step} />
      <SegmentBar step={step} />
      {isPong(state.steps) && (
        <div className="pong-lanes">
          <PlayerLane player={state.players[0]} index={0} signal="emg_left" state={state} step={step} />
          <PlayerLane player={state.players[1]} index={1} signal="emg_right" state={state} step={step} />
        </div>
      )}
    </div>
  )
}

/** Стадия «подключаем»: статус каждого датчика, без кнопок калибровки. */
function ConnectingPanel({ state, send }: { state: CalibratingState; send: Send }) {
  return (
    <div className="calib-running calib-connecting" data-testid="calib-connecting">
      <div className="spinner" aria-hidden />
      <h2 className="calib-big-title" aria-live="polite">
        {t.CALIB.connectingTitle}
      </h2>
      <p className="lead">{t.CALIB.connectingLead}</p>
      {state.sensors.length > 0 && (
        <ul className="connect-list">
          {state.sensors.map((sensor) => (
            <li key={sensor.signal} className="connect-row card">
              <strong>{sensorName(sensor)}</strong>
              <Chip tone={sensorTone(sensor)} icon="dot">
                {sensorStateText(sensor)}
              </Chip>
            </li>
          ))}
        </ul>
      )}
      {state.connect_error && (
        <div className="calib-fail" role="alert" data-testid="connect-error">
          <p className="calib-fail-reason card">{state.connect_error}</p>
        </div>
      )}
      <div className="calib-actions calib-actions-end">
        <BackButton send={send} />
        {state.connect_error && (
          <button
            type="button"
            className="go"
            data-primary=""
            autoFocus
            onClick={() => send({ action: 'calibration_restart' })}
          >
            {t.CALIB.retry}
          </button>
        )}
      </div>
    </div>
  )
}

/** Стадия «приготовьтесь» перед шагом ЭМГ: крупная цифра отсчёта 5…1. */
function CountdownPanel({
  step,
  state,
  send,
}: {
  step: CalibrationStepView | null
  state: CalibratingState
  send: Send
}) {
  const digit = countdownDigit(state)
  return (
    <div className="calib-running calib-countdown" data-testid="calib-countdown">
      {step && <StepNumber step={step} state={state} />}
      <h2 className="calib-big-title">{step ? t.CALIB.countdownLead(countdownTitle(step)) : t.CALIB.getReady}</h2>
      {step && (
        <p className="countdown-task" data-testid="countdown-task">
          {t.CALIB.cycleLead}
        </p>
      )}
      <div className="big-digit-live" aria-live="polite" aria-atomic="true" aria-label={t.CALIB.countdownLabel}>
        {digit !== null && (
          <span key={digit} className="big-digit" data-testid="big-digit">
            {digit}
          </span>
        )}
      </div>
      <div className="calib-actions calib-actions-end">
        <BackButton send={send} />
      </div>
    </div>
  )
}

function BackButton({ send }: { send: Send }) {
  return (
    <button type="button" className="ghost" onClick={() => send({ action: 'back' })}>
      <Icon name="back" />
      {t.BACK}
    </button>
  )
}

/** Подтверждение упрощённой шкалы: по умолчанию в фокусе «Отмена», Escape закрывает вопрос. */
function SimplifyQuestion({ send, close }: { send: Send; close: () => void }) {
  return (
    <div
      className="calib-fail"
      role="alertdialog"
      tabIndex={-1} // щелчок по тексту оставляет фокус в диалоге, и Escape не уходит в «Назад»
      aria-labelledby="simplify-title"
      aria-describedby="simplify-lead"
      onKeyDown={(event) => {
        if (event.key !== 'Escape') return
        event.stopPropagation() // иначе Escape увёл бы с экрана калибровки
        close()
      }}
    >
      <h2 id="simplify-title">{t.CALIB.simplifyTitle}</h2>
      <p id="simplify-lead" className="calib-fail-reason calib-question card">
        {t.CALIB.simplifyLead}
      </p>
      <div className="calib-actions">
        <button type="button" className="ghost" autoFocus onClick={close}>
          {t.CALIB.simplifyCancel}
        </button>
        <button
          type="button"
          className="go"
          onClick={() => {
            close()
            send({ action: 'calibration_simplified' })
          }}
        >
          {t.CALIB.simplifyConfirm}
        </button>
      </div>
    </div>
  )
}

/** Сбой шага: красная плашка с причиной, «Повторить» (в понге — по игроку) и «Назад».
 * Проваленную задачу ЭЭГ повторяют отдельно, покой можно переснять тоже. */
function FailedPanel({ step, state, send }: { step: CalibrationStepView; state: CalibratingState; send: Send }) {
  const rest = step.step === 'focus' ? state.steps.find((s) => s.step === 'baseline') : undefined
  const perPlayer = step.signals.length > 1
  const failed = failedSignals(step)
  const targets = perPlayer ? (failed.length > 0 ? failed : step.signals) : []
  const [asking, setAsking] = useState(false)
  const canSimplify = step.step === 'focus' && state.can_simplify === true
  if (asking && canSimplify) return <SimplifyQuestion send={send} close={() => setAsking(false)} />
  return (
    <div className="calib-fail" role="alert">
      <span className="badge badge-bad">
        <Icon name="x" />
      </span>
      <h2>{t.CALIB.failedTitle}</h2>
      {perPlayer ? (
        <ul className="calib-fail-list">
          {targets.map((signal) => (
            <li key={signal} className="calib-fail-reason card">
              <strong>{t.CALIB.player(step.signals.indexOf(signal) + 1)}</strong>
              {partOf(step, signal).reason_text?.trim() || t.CALIB.failedDefault}
            </li>
          ))}
        </ul>
      ) : (
        <p className="calib-fail-reason card">{statusText(step)}</p>
      )}
      <div className="calib-actions">
        <BackButton send={send} />
        {rest && (
          <button type="button" className="ghost" onClick={() => send({ action: 'calibration_retry', value: rest.id })}>
            {t.CALIB.redoRest}
          </button>
        )}
        {canSimplify && (
          <button type="button" className="ghost" onClick={() => setAsking(true)}>
            {t.CALIB.simplify}
          </button>
        )}
        {perPlayer ? (
          targets.map((signal, i) => (
            <button
              key={signal}
              type="button"
              className="ghost"
              data-primary={i === 0 ? '' : undefined}
              autoFocus={i === 0}
              onClick={() => send({ action: 'calibration_retry', value: signal })}
            >
              {t.CALIB.recalibratePlayer(step.signals.indexOf(signal) + 1)}
            </button>
          ))
        ) : (
          <button
            type="button"
            className="go"
            data-primary=""
            autoFocus
            onClick={() => send({ action: 'calibration_retry', value: step.id })}
          >
            {rest ? t.CALIB.retryTask : t.CALIB.retry}
          </button>
        )}
      </div>
    </div>
  )
}

function LostPanel({ send }: { send: Send }) {
  return (
    <div className="calib-fail" role="alert">
      <span className="badge badge-bad">
        <Icon name="offline" />
      </span>
      <h2>{t.CALIB.link.lost}</h2>
      <p className="calib-fail-reason card">{t.CALIB.linkLostHint}</p>
      <div className="calib-actions">
        <BackButton send={send} />
        <button
          type="button"
          className="go"
          data-primary=""
          autoFocus
          onClick={() => send({ action: 'calibration_restart' })}
        >
          {t.CALIB.retry}
        </button>
      </div>
    </div>
  )
}

/** Кнопки «перекалибровать» своей дисциплины: понг по игрокам, футбол по датчикам, дартс по шагам. */
function recalibrations(state: CalibratingState): { label: string; value: string }[] {
  const muscles = state.steps.filter((s) => s.signals.some((name) => name.startsWith('emg')))
  const buttons: { label: string; value: string }[] = []
  if (isPong(state.steps)) {
    muscles[0]?.signals.forEach((signal, i) => buttons.push({ label: t.CALIB.recalibratePlayer(i + 1), value: signal }))
  } else if (muscles.length > 1) {
    muscles.forEach((s, i) => buttons.push({ label: t.CALIB.recalibrateSensor(i + 1), value: s.id }))
  } else if (muscles[0]) {
    buttons.push({ label: t.CALIB.recalibrateEmg, value: muscles[0].id })
  }
  const eeg = state.steps.filter((s) => s.signals.includes('eeg'))
  const phases = eeg.some((s) => s.step === 'focus')
  eeg.filter((s) => s.status !== 'skipped').forEach((s) => {
    const label = !phases ? t.CALIB.recalibrateEeg : s.step === 'focus' ? t.CALIB.recalibrateTask : t.CALIB.recalibrateRest
    buttons.push({ label, value: s.id })
  })
  return buttons
}

/** Сила последнего рывка по датчикам: волонтёр видит, долетит ли бросок или удар. */
function Strikes({
  tracks,
  names,
  strikes,
  reach,
}: {
  tracks: readonly string[]
  names: Record<string, string>
  strikes: Record<string, number>
  /** Порог долёта из настроек стенда. */
  reach: number
}) {
  return (
    <ul className="strikes" aria-label={t.CALIB.strikeTitle} aria-live="polite">
      <li className="strikes-title">{t.CALIB.strikeTitleReach(forceText(reach))}</li>
      {tracks.map((signal) => {
        const force = strikes[signal]
        const reaches = force !== undefined && force >= reach
        return (
          <li
            key={signal}
            data-testid={`strike-${signal}`}
            className={`strike card${force === undefined ? '' : reaches ? ' strike-good' : ' strike-short'}`}
          >
            <span>{trackLabel(signal, names)}</span>
            <b>{force === undefined ? t.CALIB.strikeNone : `${forceText(force)}: ${strikeText(force, reach)}`}</b>
          </li>
        )
      })}
    </ul>
  )
}

/** Проверка сигнала: живой график, подсказки и решение волонтёра. */
function CheckPanel({
  state,
  discipline,
  config,
  send,
}: {
  state: CalibratingState
  discipline: string
  config: BridgeConfig
  send: Send
}) {
  const { store, strikes } = useSignalStream(config)
  const tracks = useMemo(() => trackSignals(state.steps), [state.steps])
  const names = useMemo(() => trackNamesFor(discipline), [discipline])
  // в понге рывки ничего не бросают: сила нужна только дартсу и футболу
  const thrown = isPong(state.steps) ? [] : tracks.filter((s) => s.startsWith('emg'))
  return (
    <div className="check">
      <header className="check-head">
        <h2 aria-live="polite">{t.CALIB.checkTitle}</h2>
        <p>{t.CALIB.checkLead}</p>
      </header>
      <div className="check-chart card">
        <SignalChart store={store} tracks={tracks} names={names} label={t.CALIB.checkTitle} />
      </div>
      {thrown.length > 0 && (
        <Strikes tracks={thrown} names={names} strikes={strikes} reach={state.reach_force ?? DEFAULT_REACH_FORCE} />
      )}
      <ul className="check-tips">
        {checkTips(discipline, state).map((tip) => (
          <li key={tip}>{tip}</li>
        ))}
      </ul>
      <div className="calib-actions">
        <div className="calib-actions-side">
          {recalibrations(state).map((button) => (
            <button
              key={button.value}
              type="button"
              className="ghost slim"
              onClick={() => send({ action: 'calibration_retry', value: button.value })}
            >
              {button.label}
            </button>
          ))}
        </div>
        <div className="calib-actions-side">
          <BackButton send={send} />
          <button
            type="button"
            className="go"
            data-primary=""
            autoFocus
            onClick={() => send({ action: 'calibration_continue' })}
          >
            {t.CALIB.proceed}
            <Icon name="arrow" />
          </button>
        </div>
      </div>
    </div>
  )
}

function TopChips({ state }: { state: CalibratingState }) {
  return (
    <div className="calib-chips">
      {state.sensors.map((sensor) => (
        <Chip key={sensor.signal} tone={sensorTone(sensor)} icon="dot">
          {sensorText(sensor)}
        </Chip>
      ))}
    </div>
  )
}

/** Экран «Калибровка»: шаги слева, активный шаг или проверка сигнала в центре. */
export function CalibrationScreen({
  state,
  discipline,
  config,
  send,
}: {
  state: CalibratingState
  discipline: string
  config: BridgeConfig
  send: Send
}) {
  const active = activeStep(state)
  const failed = state.steps.find((s) => s.status === 'failed')
  const lost = state.link === 'lost'

  const stage = calibrationStage(state)
  const review = stage === 'review'
  const connecting = stage === 'connecting' && !state.ready

  let main
  if (lost) main = <LostPanel send={send} />
  else if (failed) main = <FailedPanel step={failed} state={state} send={send} />
  else if (review) main = <CheckPanel state={state} discipline={discipline} config={config} send={send} />
  else if (connecting && (state.sensors.length > 0 || state.connect_error)) main = <ConnectingPanel state={state} send={send} />
  else if (active && isEegStep(active) && (stage === 'countdown' || stage === 'running'))
    main = <GazePanel step={active} state={state} send={send} />
  else if (stage === 'countdown') main = <CountdownPanel step={active} state={state} send={send} />
  else if (active) {
    main = (
      <div className="calib-running">
        <StepNumber step={active} state={state} />
        <StepPanel step={active} state={state} />
        <div className="calib-actions calib-actions-end">
          <BackButton send={send} />
        </div>
      </div>
    )
  } else {
    main = (
      <div className="calib-running">
        <div className="spinner" aria-hidden />
        <p className="lead">{t.CALIB.link.connecting}</p>
      </div>
    )
  }

  return (
    <div className="calib" data-link={state.link}>
      <header className="calib-top">
        <h1>{t.CALIB.title}</h1>
        {!connecting && <TopChips state={state} />}
      </header>
      <div className="calib-body">
        <ol className="calib-steps" aria-label={t.CALIB.steps}>
          {state.steps.map((step) => (
            <StepCard key={step.id} step={step} active={step === active && !review} state={state} send={send} />
          ))}
        </ol>
        <section className="calib-main">{main}</section>
      </div>
      {active && stage === 'running' && !failed && !lost && (
        <p className="sr-only" role="status">
          {`${stepTitle(active)}: ${statusText(active)}. ${stepSubtitle(active)}`}
        </p>
      )}
    </div>
  )
}
