import { NeuroPlayStatus } from './NeuroPlayStatus.tsx'
import { Select } from './Select.tsx'
import type { SelectOption } from './Select.tsx'
import { SensorList } from './SensorList.tsx'
import * as t from './texts.ts'
import type { Command, SetupFields, StateView } from './types.ts'

type SetupState = Extract<StateView, { kind: 'setup' }>

function modeOptions(current: string): SelectOption[] {
  const options: SelectOption[] = [
    { value: 'hardware', label: t.SETUP.sensorsHardware },
    { value: 'emulate', label: t.SETUP.sensorsEmulate },
  ]
  // «Мост отдельно» нужен разработчику: обычному админу его не предлагаем, пока он не выбран.
  if (current === '') options.push({ value: '', label: t.SETUP.sensorsExternal })
  return options
}

const roleTitles = (discipline: string | null): Record<string, string> =>
  discipline === 'football' ? { ...t.SETUP.roles, ...t.SETUP.footballRoles } : t.SETUP.roles

/** Раздел «Датчики»: режим и живой список датчиков по ролям дисциплины. */
export function SensorsSection({
  state,
  fields,
  setFields,
  send,
  notice = null,
  frozen = false,
}: {
  state: SetupState
  fields: SetupFields
  setFields: (update: (fields: SetupFields) => SetupFields) => void
  send: (command: Command) => void
  /** Отказ ядра на последнюю команду: показываем под списком, не молча. */
  notice?: string | null
  /** Настройки сохранены: список показывает последний вид, пока датчики отпускаются. */
  frozen?: boolean
}) {
  if (!state.sensors_available) return null

  // поток виден, если он есть в списке и в эфире
  const noStream = !(state.sensors?.devices ?? []).some((d) => d.kind === 'lsl' && d.in_range)
  const program = fields.sensors === 'hardware' ? (state.neuroplay ?? null) : null

  return (
    <div className="setup-field setup-sensors">
      <span className="setup-label" id="setup-sensors-label">
        {t.SETUP.sensors}
      </span>
      <Select
        labelId="setup-sensors-label"
        value={fields.sensors}
        options={modeOptions(fields.sensors)}
        onChange={(sensors) => setFields((f) => ({ ...f, sensors }))}
      />
      <span className="setup-hint">{t.SETUP.sensorsModeHint[fields.sensors] ?? ''}</span>
      {program && <NeuroPlayStatus view={program} send={send} noStream={noStream} />}
      {fields.sensors === 'hardware' && (
        <SensorList
          sensors={state.sensors}
          roles={state.roles}
          titles={roleTitles(state.discipline)}
          rolesKnown={state.roles_known ?? state.roles.length > 0}
          send={send}
          notice={notice}
          frozen={frozen}
        />
      )}
      {/* путь нужен редко: ниже списка, чтобы поиск и его ошибки были на виду */}
      {program && (
        <label className="setup-field">
          <span className="setup-label">{t.SETUP.neuroplayPath}</span>
          <span className="setup-input">
            <input
              value={fields.neuroplay_path ?? ''}
              spellCheck={false}
              autoComplete="off"
              onChange={(event) => {
                const neuroplay_path = event.target.value
                setFields((f) => ({ ...f, neuroplay_path }))
              }}
            />
          </span>
        </label>
      )}
    </div>
  )
}
