import { Notice } from './Notice.tsx'
import { Select } from './Select.tsx'
import * as t from './texts.ts'
import type { SetupFields, StateView } from './types.ts'

type SetupState = Extract<StateView, { kind: 'setup' }>

const EEG_TASKS = [
  { value: 'count', label: t.SETUP.eegTaskCount },
  { value: 'gaze', label: t.SETUP.eegTaskGaze },
]

/** Настройки правил на стенде: задача ЭЭГ (дартс) и один датчик (футбол). Дисциплину сообщает сервер. */
export function StationOptions({
  state,
  fields,
  setFields,
}: {
  state: SetupState
  fields: SetupFields
  setFields: (update: (fields: SetupFields) => SetupFields) => void
}) {
  if (state.discipline === 'darts') {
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
  if (state.discipline !== 'football') return null
  const forced = state.single_sensor_server === true
  return (
    <div className="setup-field" data-testid="single-sensor">
      <label className="setup-check-row">
        <input
          type="checkbox"
          checked={forced || fields.single_sensor}
          disabled={forced}
          onChange={(event) => {
            const single_sensor = event.target.checked
            setFields((f) => ({ ...f, single_sensor }))
          }}
        />
        <span>{t.SETUP.singleSensor}</span>
      </label>
      <span className="setup-hint">{forced ? t.SETUP.singleSensorServer : t.SETUP.singleSensorHint}</span>
      {state.roles_hint && (
        <Notice tone="warn" testId="roles-hint">
          {state.roles_hint}
        </Notice>
      )}
    </div>
  )
}
