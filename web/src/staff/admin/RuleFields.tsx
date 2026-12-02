import { DISCIPLINE_NAMES } from '../../shared/messages.ts'
import type { Discipline } from '../../shared/types.ts'
import { NUMBER_RULES } from './ruleDraft.ts'
import type { RuleDraft } from './ruleDraft.ts'

interface Props {
  code: Discipline
  draft: RuleDraft
  onChange: (draft: RuleDraft) => void
}

/** Настройки правил дисциплины (docs/rules.md). */
export function RuleFields({ code, draft, onChange }: Props) {
  const name = DISCIPLINE_NAMES[code]
  return (
    <div className="discipline-fields discipline-rules">
      {NUMBER_RULES[code].map((spec) => (
        <label key={spec.id} className="field">
          {spec.label}
          <span className="with-unit">
            <input
              type="number"
              min={spec.min}
              max={spec.max}
              step={spec.odd ? 2 : 1}
              aria-label={`${spec.label}, ${spec.unit} (${name})`}
              value={draft.numbers[spec.id] ?? ''}
              onChange={(e) =>
                onChange({ ...draft, numbers: { ...draft.numbers, [spec.id]: e.target.value } })
              }
            />
            <span className="unit" aria-hidden>
              {spec.unit}
            </span>
          </span>
        </label>
      ))}
      {code === 'football' && (
        <label className="field">
          <span>
            <input
              type="checkbox"
              checked={draft.singleSensor}
              onChange={(e) => onChange({ ...draft, singleSensor: e.target.checked })}
            />{' '}
            Один датчик
          </span>
          <small className="field-hint">Запасной режим BCI-футбола</small>
        </label>
      )}
    </div>
  )
}
