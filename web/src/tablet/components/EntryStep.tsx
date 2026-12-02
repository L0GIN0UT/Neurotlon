import { useEffect, useState } from 'react'
import { DEFAULT_RULES, SET_POINTS_MAX, SNAKE_MAX } from '../../shared/rules.ts'
import type { Rules } from '../../shared/rules.ts'
import type { Discipline, Reason } from '../api.ts'
import { REASONS, REASON_TEXTS } from '../messages.ts'
import {
  emptyForm,
  parseNumber,
  partProblem,
  sectionPointsProblem,
  stepPoints,
  toEntries,
} from '../entryForm.ts'
import type { EntryDraft, PersonForm } from '../entryForm.ts'
import { PayloadError } from '../payload.ts'
import type { EntryInput } from '../payload.ts'
import { personLabel } from '../people.ts'
import type { Person } from '../people.ts'
import { POINTS_MAX, POINTS_STEP, sectionLimit } from '../scoring/placeholder.ts'

function formatTime(seconds: number): string {
  const m = Math.floor(seconds / 60)
  const s = seconds % 60
  return `${m}:${String(s).padStart(2, '0')}`
}

/** Таймер для волонтёра: только подсказка, на запись не влияет. */
export function Timer({ durationS }: { durationS: number }) {
  const [left, setLeft] = useState(durationS)
  const [running, setRunning] = useState(false)

  useEffect(() => {
    if (!running) return
    const timer = setInterval(() => setLeft((value) => Math.max(0, value - 1)), 1000)
    return () => clearInterval(timer)
  }, [running])

  const over = left === 0
  return (
    <div className="timer" role="timer" aria-label="Таймер секции">
      <output className={over ? 'over' : ''}>{formatTime(left)}</output>
      {over && <span>Время вышло</span>}
      <button type="button" onClick={() => setRunning((on) => !on)} disabled={over}>
        {running ? 'Стоп' : 'Старт'}
      </button>
      <button
        type="button"
        onClick={() => {
          setRunning(false)
          setLeft(durationS)
        }}
      >
        Сбросить
      </button>
    </div>
  )
}

interface FieldsProps {
  discipline: Discipline
  form: PersonForm
  maxPoints: number | null
  rules: Rules
  /** Понг: оба доиграли, очки берутся из счёта по сетам. */
  bySets: boolean
  onChange: (form: PersonForm) => void
}

function Stepper({
  label,
  action,
  value,
  max,
  onChange,
}: {
  label: string
  /** Что меняют кнопки, для их доступных имён. */
  action: string
  value: string
  max: number
  onChange: (value: string) => void
}) {
  return (
    <div className="stepper">
      <button
        type="button"
        aria-label={`Уменьшить ${action} на 1`}
        onClick={() => onChange(stepPoints(value, -1, max))}
      >
        −
      </button>
      <label className="field grow">
        {label}
        <input
          type="number"
          inputMode="numeric"
          min={0}
          max={max}
          step={POINTS_STEP}
          value={value}
          onChange={(e) => onChange(e.target.value)}
        />
      </label>
      <button
        type="button"
        aria-label={`Увеличить ${action} на 1`}
        onClick={() => onChange(stepPoints(value, 1, max))}
      >
        +
      </button>
    </div>
  )
}

function SectionFields({
  form,
  maxPoints,
  rules,
  onChange,
}: Pick<FieldsProps, 'form' | 'onChange' | 'maxPoints' | 'rules'>) {
  const limit = sectionLimit(maxPoints)
  const problem = sectionPointsProblem(form.points, maxPoints)
  return (
    <div className="stack">
      <Stepper
        label="Очки за секцию"
        action="очки за секцию"
        value={form.points}
        max={limit}
        onChange={(points) => onChange({ ...form, points })}
      />
      <p className={problem ? 'error' : 'hint'}>{problem ?? `Целое число от 0 до ${limit}`}</p>
      <p className="hint">
        Бросков: {rules.throws ?? DEFAULT_RULES.darts.throws}, за бросок 2, 1 или 0 очков
      </p>
    </div>
  )
}

function FootballFields({ form, rules, onChange }: Pick<FieldsProps, 'form' | 'rules' | 'onChange'>) {
  const goalMax = rules.goal_balls ?? DEFAULT_RULES.football.goal_balls
  const problem =
    partProblem('Змейка', form.snake, SNAKE_MAX) ?? partProblem('Ворота', form.goal, goalMax)
  const total = parseNumber(form.snake) + parseNumber(form.goal)
  return (
    <div className="stack">
      <Stepper
        label={`Змейка (0–${SNAKE_MAX})`}
        action="змейку"
        value={form.snake}
        max={SNAKE_MAX}
        onChange={(snake) => onChange({ ...form, snake })}
      />
      <Stepper
        label={`Ворота (0–${goalMax})`}
        action="ворота"
        value={form.goal}
        max={goalMax}
        onChange={(goal) => onChange({ ...form, goal })}
      />
      <p className={problem ? 'error' : 'hint'}>
        {problem ??
          (Number.isInteger(total)
            ? `Очки за секцию: ${total}`
            : 'Змейка: минус балл за каждый сбитый конус. Ворота: 1 балл за гол')}
      </p>
    </div>
  )
}

function SetsFields({
  people,
  rules,
  sets,
  onChange,
}: {
  people: Person[]
  rules: Rules
  sets: [string, string][]
  onChange: (sets: [string, string][]) => void
}) {
  const pong = { ...DEFAULT_RULES.pong, ...rules }
  const rows = Array.from({ length: pong.sets }, (_, i): [string, string] => sets[i] ?? ['', ''])
  return (
    <fieldset className="stack">
      <legend>Счёт по сетам</legend>
      <p className="hint">
        Сет до {pong.points_to_win} очков, сетов в матче: {pong.sets}
        {pong.sets > 1 && '. Несыгранные сеты оставьте пустыми'}
      </p>
      {rows.map((row, index) => (
        <div key={index} className="row set-row">
          {people.slice(0, 2).map((person, side) => (
            <label key={person.code} className="field grow">
              Сет {index + 1}: {personLabel(person)}
              <input
                type="number"
                inputMode="numeric"
                min={0}
                max={Math.min(pong.points_to_win, SET_POINTS_MAX)}
                value={row[side]}
                onChange={(e) => {
                  const next = rows.map((r): [string, string] => [r[0], r[1]])
                  const changed = next[index]
                  if (changed) changed[side] = e.target.value
                  onChange(next)
                }}
              />
            </label>
          ))}
        </div>
      ))}
    </fieldset>
  )
}

function PongFields({ form, onChange }: Pick<FieldsProps, 'form' | 'onChange'>) {
  return (
    <label className="field">
      Очки
      <input
        type="number"
        inputMode="numeric"
        min={0}
        max={POINTS_MAX}
        value={form.points}
        onChange={(e) => onChange({ ...form, points: e.target.value })}
      />
    </label>
  )
}

function PersonEntry({
  discipline,
  person,
  heading,
  form,
  maxPoints,
  rules,
  bySets,
  onChange,
}: FieldsProps & { person: Person; heading: string | null }) {
  const name = personLabel(person)
  return (
    <fieldset className="stack">
      <legend>{heading ? `${heading}: ${name}` : name}</legend>
      <div className="row segmented" role="group" aria-label={`Итог: ${name}`}>
        <button
          type="button"
          className={form.completed ? 'toggle on' : 'toggle'}
          aria-pressed={form.completed}
          onClick={() => onChange({ ...form, completed: true })}
        >
          Пройдено
        </button>
        <button
          type="button"
          className={form.completed ? 'toggle' : 'toggle on'}
          aria-pressed={!form.completed}
          onClick={() => onChange({ ...form, completed: false })}
        >
          Не пройдено
        </button>
      </div>
      {form.completed ? (
        <>
          {discipline === 'darts' && (
            <SectionFields form={form} maxPoints={maxPoints} rules={rules} onChange={onChange} />
          )}
          {discipline === 'football' && (
            <FootballFields form={form} rules={rules} onChange={onChange} />
          )}
          {discipline === 'pong' && !bySets && <PongFields form={form} onChange={onChange} />}
        </>
      ) : (
        <div className="stack">
          <label className="field">
            Причина
            <select
              value={form.reason}
              onChange={(e) => onChange({ ...form, reason: e.target.value as Reason })}
            >
              {REASONS.map((reason) => (
                <option key={reason} value={reason}>
                  {REASON_TEXTS[reason]}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            Комментарий (необязательно)
            <input
              value={form.comment}
              maxLength={200}
              onChange={(e) => onChange({ ...form, comment: e.target.value })}
            />
          </label>
        </div>
      )}
    </fieldset>
  )
}

interface Props {
  discipline: Discipline
  people: Person[]
  durationS: number
  /** Лимит очков за секцию (дартс, футбол); у понга null. */
  maxPoints: number | null
  /** Настройки правил дисциплины. */
  rules?: Rules
  draft: EntryDraft
  onDraft: (draft: EntryDraft) => void
  onBack: () => void
  onNext: (entries: EntryInput[], winner: string | null) => void
}

export function EntryStep({
  discipline,
  people,
  durationS,
  maxPoints,
  rules = {},
  draft,
  onDraft,
  onBack,
  onNext,
}: Props) {
  const [error, setError] = useState<string | null>(null)
  const completedPeople = people.filter((p) => draft.forms[p.code]?.completed ?? true)
  const bySets = discipline === 'pong' && completedPeople.length === people.length

  function next() {
    try {
      const { entries, winner } = toEntries(discipline, people, draft, maxPoints, rules)
      setError(null)
      onNext(entries, winner)
    } catch (e) {
      setError(e instanceof PayloadError ? e.message : 'Проверьте введённые данные')
    }
  }

  return (
    <section className="card stack">
      <h1>Ввод результата</h1>
      <Timer durationS={durationS} />
      {people.map((person, index) => (
        <PersonEntry
          key={person.code}
          discipline={discipline}
          person={person}
          heading={discipline === 'pong' ? `Игрок ${index + 1}` : null}
          form={draft.forms[person.code] ?? emptyForm()}
          maxPoints={maxPoints}
          rules={rules}
          bySets={bySets}
          onChange={(form) => onDraft({ ...draft, forms: { ...draft.forms, [person.code]: form } })}
        />
      ))}
      {bySets && (
        <SetsFields
          people={people}
          rules={rules}
          sets={draft.sets}
          onChange={(sets) => onDraft({ ...draft, sets })}
        />
      )}
      {discipline === 'pong' && (
        <fieldset className="stack">
          <legend>Победитель</legend>
          <div className="row segmented">
            {completedPeople.map((person) => (
              <button
                key={person.code}
                type="button"
                className={draft.winner === person.code ? 'toggle on' : 'toggle'}
                aria-pressed={draft.winner === person.code}
                onClick={() => onDraft({ ...draft, winner: person.code })}
              >
                Победил {personLabel(person)}
              </button>
            ))}
          </div>
        </fieldset>
      )}
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      <div className="row">
        <button type="button" onClick={onBack}>
          Назад
        </button>
        <button type="button" className="primary" onClick={next}>
          К сводке
        </button>
      </div>
    </section>
  )
}
