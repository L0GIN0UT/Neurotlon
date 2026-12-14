import { DEFAULT_REACH_FORCE, REACH_PERCENTS } from './calibration.ts'
import { BreakablePath, Notice } from './Notice.tsx'
import { Select } from './Select.tsx'
import * as t from './texts.ts'
import type { SetupFields, StateView } from './types.ts'

type SetupState = Extract<StateView, { kind: 'setup' }>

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

const HOLD_SECONDS = [0, 0.5, 1, 1.5, 2, 3, 4, 5]
const EXPAND_SECONDS = [1, 2, 3, 4, 5, 7, 10]

function SecondsOption({
  id,
  label,
  hint,
  value,
  list,
  onChange,
}: {
  id: string
  label: string
  hint: string
  value: number
  list: readonly number[]
  onChange: (value: number) => void
}) {
  // вписанное в файл вручную значение не из списка тоже показывается
  const values = [...new Set([...list, value])].sort((a, b) => a - b)
  return (
    <div className="setup-field" data-testid={id}>
      <span className="setup-label" id={`setup-${id}-label`}>
        {label}
      </span>
      <Select
        labelId={`setup-${id}-label`}
        value={String(value)}
        options={values.map((v) => ({ value: String(v), label: String(v).replace('.', ',') }))}
        onChange={(next) => onChange(Number(next))}
      />
      <span className="setup-hint">{hint}</span>
    </div>
  )
}

/** Дартс: круг прицела после открытия глаз. */
function CircleOptions({ fields, setFields }: Omit<OptionProps, 'state'>) {
  return (
    <>
      <SecondsOption
        id="circle-hold"
        label={t.SETUP.circleHold}
        hint={t.SETUP.circleHoldHint}
        value={fields.circle_hold_s ?? 1}
        list={HOLD_SECONDS}
        onChange={(circle_hold_s) => setFields((f) => ({ ...f, circle_hold_s }))}
      />
      <SecondsOption
        id="circle-expand"
        label={t.SETUP.circleExpand}
        hint={t.SETUP.circleExpandHint}
        value={fields.circle_expand_s ?? 3}
        list={EXPAND_SECONDS}
        onChange={(circle_expand_s) => setFields((f) => ({ ...f, circle_expand_s }))}
      />
    </>
  )
}

/** Настройки правил на стенде: круг прицела (дартс) и один датчик (футбол). Дисциплину сообщает сервер. */
export function StationOptions({ state, fields, setFields }: OptionProps) {
  if (state.discipline === 'darts') return <CircleOptions fields={fields} setFields={setFields} />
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
      {state.roles_hint && !fields.single_sensor && (
        <Notice tone="warn" testId="roles-hint">
          {state.roles_hint}
        </Notice>
      )}
    </div>
  )
}
