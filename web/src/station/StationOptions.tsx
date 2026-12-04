import { DEFAULT_REACH_FORCE, REACH_PERCENTS } from './calibration.ts'
import { DOT_SPEEDS, dotMotion } from './eegDot.ts'
import { BreakablePath, Notice } from './Notice.tsx'
import { Select } from './Select.tsx'
import * as t from './texts.ts'
import type { SetupFields, StateView } from './types.ts'

type SetupState = Extract<StateView, { kind: 'setup' }>

const EEG_TASKS = [
  { value: 'attention', label: t.SETUP.eegTaskAttention },
  { value: 'count', label: t.SETUP.eegTaskCount },
]

const DOT_OPTIONS = DOT_SPEEDS.map((value) => ({ value, label: t.SETUP.dotSpeeds[value] }))

type OptionProps = {
  state: SetupState
  fields: SetupFields
  setFields: (update: (fields: SetupFields) => SetupFields) => void
}

/** Отладочная запись сигналов: только с настоящими датчиками, предупреждение видно всегда. */
export function RecordOption({ state, fields, setFields }: OptionProps) {
  if (!state.sensors_available || fields.sensors !== 'hardware') return null
  return (
    <div className="setup-field" data-testid="record-signals">
      <label className="setup-check-row">
        <input
          type="checkbox"
          checked={fields.record_signals ?? false}
          onChange={(event) => {
            const record_signals = event.target.checked
            setFields((f) => ({ ...f, record_signals }))
          }}
        />
        <span>{t.SETUP.recordSignals}</span>
      </label>
      <span className="setup-hint warn">{t.SETUP.recordSignalsWarning}</span>
      {state.recordings_dir && (
        <span className="setup-hint">
          {t.SETUP.recordSignalsFolder}: <BreakablePath path={state.recordings_dir} />
        </span>
      )}
    </div>
  )
}

/** Порог долёта: только там, где сила рывка решает, долетит ли (дартс и футбол). */
export function ReachOption({ state, fields, setFields }: OptionProps) {
  if (state.discipline !== 'darts' && state.discipline !== 'football') return null
  const current = Math.round((fields.reach_force ?? DEFAULT_REACH_FORCE) * 100)
  // вписанное в файл вручную значение не из списка тоже показывается
  const percents = [...new Set([...REACH_PERCENTS, current])].sort((a, b) => a - b)
  return (
    <div className="setup-field" data-testid="reach-force">
      <span className="setup-label" id="setup-reach-label">
        {t.SETUP.reachForce}
      </span>
      <Select
        labelId="setup-reach-label"
        value={String(current)}
        options={percents.map((p) => ({ value: String(p), label: `${p} %` }))}
        onChange={(value) => setFields((f) => ({ ...f, reach_force: Number(value) / 100 }))}
      />
      <span className="setup-hint">{t.SETUP.reachForceHint}</span>
    </div>
  )
}

/** Задача калибровки ЭЭГ. */
function EegOptions({ fields, setFields }: Omit<OptionProps, 'state'>) {
  return (
    <div className="setup-field" data-testid="eeg-task">
      <span className="setup-label" id="setup-eeg-task-label">
        {t.SETUP.eegTask}
      </span>
      <Select
        labelId="setup-eeg-task-label"
        value={fields.eeg_task}
        options={EEG_TASKS}
        onChange={(eeg_task) => setFields((f) => ({ ...f, eeg_task }))}
      />
      <span className="setup-hint">{t.SETUP.eegTaskHint[fields.eeg_task] ?? ''}</span>
    </div>
  )
}

/** Скорость точки: только там, где участник за ней следит. */
function DotSpeedOption({ fields, setFields }: Omit<OptionProps, 'state'>) {
  if (fields.eeg_task !== 'attention') return null
  return (
    <div className="setup-field" data-testid="dot-speed">
      <span className="setup-label" id="setup-dot-speed-label">
        {t.SETUP.dotSpeed}
      </span>
      <Select
        labelId="setup-dot-speed-label"
        value={dotMotion(fields.dot_speed)}
        options={DOT_OPTIONS}
        onChange={(dot_speed) => setFields((f) => ({ ...f, dot_speed }))}
      />
      <span className="setup-hint">{t.SETUP.dotSpeedHint}</span>
    </div>
  )
}

/** Настройки правил на стенде: задача ЭЭГ (дартс) и один датчик (футбол). Дисциплину сообщает сервер. */
export function StationOptions({ state, fields, setFields }: OptionProps) {
  if (state.discipline === 'darts') {
    return (
      <>
        <EegOptions fields={fields} setFields={setFields} />
        <DotSpeedOption fields={fields} setFields={setFields} />
      </>
    )
  }
  if (state.discipline !== 'football') return null
  return (
    <div className="setup-field" data-testid="single-sensor">
      <label className="setup-check-row">
        <input
          type="checkbox"
          checked={fields.single_sensor}
          onChange={(event) => {
            const single_sensor = event.target.checked
            setFields((f) => ({ ...f, single_sensor }))
          }}
        />
        <span>{t.SETUP.singleSensor}</span>
      </label>
      <span className="setup-hint">{t.SETUP.singleSensorHint}</span>
      {state.roles_hint && (
        <Notice tone="warn" testId="roles-hint">
          {state.roles_hint}
        </Notice>
      )}
    </div>
  )
}
