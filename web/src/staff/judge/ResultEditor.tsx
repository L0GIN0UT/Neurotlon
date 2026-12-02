import { useState } from 'react'
import type { FormEvent } from 'react'
import { REASONS, REASON_TEXTS } from '../../shared/messages.ts'
import { GOAL_MAX, SETS_MAX, SET_POINTS_MAX, SNAKE_MAX } from '../../shared/rules.ts'
import type { Reason } from '../../shared/types.ts'
import type { StaffApi, StoredResult } from '../api.ts'
import {
  MAX_CHANGE_REASON,
  SIMPLIFIED_EEG,
  SIMPLIFIED_EEG_HINT,
  buildPatch,
  describeResult,
  draftOf,
  lacksComponents,
  pointsLimit,
  setsOffRules,
} from '../resultPatch.ts'
import type { ResultDraft } from '../resultPatch.ts'
import { ErrorText } from '../ui.tsx'
import { useAction } from '../hooks.ts'

const STATUS_NAMES: Record<StoredResult['status'], string> = {
  entered: 'введён',
  confirmed: 'подтверждён',
  locked: 'заблокирован',
}

interface Props {
  api: StaffApi
  row: StoredResult
  /** Лимит очков за секцию дисциплины строки (дартс, футбол); null, пока не загружен. */
  maxPoints?: number | null
  /** Ударов по воротам по настройкам футбола. */
  goalBalls?: number | null
  onSaved: (row: StoredResult) => void
}

type SetField = <K extends keyof ResultDraft>(key: K, value: ResultDraft[K]) => void

function NumberField({
  label,
  value,
  max,
  onChange,
}: {
  label: string
  value: string
  max: number
  onChange: (value: string) => void
}) {
  return (
    <label className="field">
      {label}
      <input
        type="number"
        min={0}
        max={max}
        step={1}
        inputMode="numeric"
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    </label>
  )
}

function SetList({ sets, set }: { sets: [string, string][]; set: SetField }) {
  const change = (index: number, side: 0 | 1, value: string) =>
    set(
      'sets',
      sets.map((row, i): [string, string] => {
        if (i !== index) return row
        return side === 0 ? [value, row[1]] : [row[0], value]
      }),
    )
  return (
    <>
      {sets.map((row, index) => (
        <span key={index} className="row">
          <NumberField
            label={`Сет ${index + 1}: свои очки`}
            value={row[0]}
            max={SET_POINTS_MAX}
            onChange={(value) => change(index, 0, value)}
          />
          <NumberField
            label={`Сет ${index + 1}: у соперника`}
            value={row[1]}
            max={SET_POINTS_MAX}
            onChange={(value) => change(index, 1, value)}
          />
        </span>
      ))}
      <button
        type="button"
        disabled={sets.length >= SETS_MAX}
        onClick={() => set('sets', [...sets, ['', '']])}
      >
        Добавить сет
      </button>
      {sets.length > 0 && (
        <button type="button" onClick={() => set('sets', sets.slice(0, -1))}>
          Убрать сет
        </button>
      )}
    </>
  )
}

interface CompletedProps {
  row: StoredResult
  draft: ResultDraft
  limit: number
  goalMax: number
  set: SetField
}

function CompletedFields({ row, draft, limit, goalMax, set }: CompletedProps) {
  const football = row.discipline === 'football'
  const pong = row.discipline === 'pong'
  const bySets = pong && (draft.sets.length > 0 || Boolean(row.sets))
  // у футбола с разбивкой очки — сумма двух полей, отдельно их не правят
  const byParts = football && (draft.snake !== '' || draft.goal !== '' || Boolean(row.components))
  return (
    <>
      {football && (
        <>
          <NumberField
            label="Змейка"
            value={draft.snake}
            max={SNAKE_MAX}
            onChange={(value) => set('snake', value)}
          />
          <NumberField
            label="Ворота"
            value={draft.goal}
            max={goalMax}
            onChange={(value) => set('goal', value)}
          />
        </>
      )}
      {!bySets && !byParts && (
        <NumberField
          label="Очки"
          value={draft.points}
          max={limit}
          onChange={(value) => set('points', value)}
        />
      )}
      {pong && <SetList sets={draft.sets} set={set} />}
      {pong && !bySets && (
        <label className="field">
          <span>
            <input
              type="checkbox"
              checked={draft.wins === '1'}
              disabled={row.wins === 1}
              onChange={(e) => set('wins', e.target.checked ? '1' : row.wins === null ? '' : '0')}
            />{' '}
            Победитель
          </span>
          {row.wins === 1 && <small>Чтобы сменить победителя, отметьте другого игрока</small>}
        </label>
      )}
    </>
  )
}

export function ResultEditor({ api, row, maxPoints = null, goalBalls = null, onSaved }: Props) {
  const limit = pointsLimit(row, maxPoints)
  const action = useAction()
  const [draft, setDraft] = useState<ResultDraft>(() => draftOf(row))
  const [formError, setFormError] = useState<string | null>(null)
  const blocked = row.voided
    ? 'Результат аннулирован, правка недоступна.'
    : row.status === 'entered'
      ? 'Результат ещё не подтверждён.'
      : null

  function set<K extends keyof ResultDraft>(key: K, value: ResultDraft[K]) {
    setFormError(null)
    setDraft({ ...draft, [key]: value })
  }

  async function cancelTechnical() {
    const reason = draft.changeReason.trim()
    if (reason === '') {
      setFormError('Укажите причину исправления')
      return
    }
    const updated = await action.run(() =>
      api.patchResult(row.id, { technical_win: false, change_reason: reason }),
    )
    if (updated) {
      setDraft(draftOf(updated))
      onSaved(updated)
    }
  }

  async function save(event: FormEvent) {
    event.preventDefault()
    const built = buildPatch(row, draft, maxPoints, goalBalls)
    if ('error' in built) {
      setFormError(built.error)
      return
    }
    const updated = await action.run(() => api.patchResult(row.id, built.patch))
    if (updated) {
      setDraft(draftOf(updated))
      onSaved(updated)
    }
  }

  return (
    <form className="card stack" noValidate onSubmit={(e) => void save(e)} aria-label={`Правка ${row.id}`}>
      <p>
        <strong>{describeResult(row)}</strong>
        <br />
        <small>
          Статус: {STATUS_NAMES[row.status]}, версия {row.version}, источник: {row.source}
        </small>
      </p>
      {row.eeg_scale && (
        <p>
          <span className="chip warn">{SIMPLIFIED_EEG}</span> <small>{SIMPLIFIED_EEG_HINT}</small>
        </p>
      )}
      {blocked && <p className="warning">{blocked}</p>}
      {!row.voided && row.technical_win && (
        <p className="warning">
          Техническая победа. Чтобы изменить исход или счёт, сначала отмените её (причина — в поле
          ниже).{' '}
          <button type="button" disabled={action.busy} onClick={() => void cancelTechnical()}>
            Отменить техническую победу
          </button>
        </p>
      )}
      {!row.voided && row.awaiting_technical_win && (
        <p className="warning">
          Ждёт технической победы: соперник не доиграл, победа пока не засчитана ни команде, ни
          участнику. Поставить её можно формой «Техническая победа в понге».
        </p>
      )}
      {!row.voided && setsOffRules(row) && (
        <p className="warning">
          При приёме счёт по сетам не совпал с настройками понга: проверьте результат.
        </p>
      )}
      {!row.voided && lacksComponents(row) && (
        <p className="warning">
          Нет разбивки на змейку и ворота: результат не входит в командное K. Впишите оба
          значения.
        </p>
      )}
      <fieldset className="row" disabled={blocked !== null}>
        <label className="field">
          Исход
          <select
            value={draft.outcome}
            onChange={(e) => set('outcome', e.target.value as ResultDraft['outcome'])}
          >
            <option value="completed">Пройдено</option>
            <option value="not_completed">Не пройдено</option>
          </select>
        </label>
        {draft.outcome === 'completed' ? (
          <CompletedFields
            row={row}
            draft={draft}
            limit={limit}
            goalMax={goalBalls ?? GOAL_MAX}
            set={set}
          />
        ) : (
          <label className="field">
            Причина «не пройдено»
            <select
              value={draft.reason}
              onChange={(e) => set('reason', e.target.value as Reason | '')}
            >
              <option value="">—</option>
              {REASONS.map((reason) => (
                <option key={reason} value={reason}>
                  {REASON_TEXTS[reason]}
                </option>
              ))}
            </select>
          </label>
        )}
        <label className="field grow">
          Комментарий
          <input
            value={draft.comment}
            maxLength={200}
            onChange={(e) => set('comment', e.target.value)}
          />
        </label>
        <label className="field grow">
          Причина исправления (в журнал)
          <input
            value={draft.changeReason}
            maxLength={MAX_CHANGE_REASON}
            onChange={(e) => set('changeReason', e.target.value)}
          />
        </label>
        <button type="submit" className="primary" disabled={action.busy}>
          Сохранить правку
        </button>
      </fieldset>
      <ErrorText error={formError ?? action.error} />
    </form>
  )
}
