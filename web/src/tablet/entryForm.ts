import { DEFAULT_RULES, SNAKE_MAX, matchProblem, mirrorSets, ownPoints, setsWinner } from '../shared/rules.ts'
import type { Components, Rules, SetScore } from '../shared/rules.ts'
import type { Discipline, Reason } from './api.ts'
import { PayloadError, validateEntries } from './payload.ts'
import type { EntryInput } from './payload.ts'
import type { Person } from './people.ts'
import {
  POINTS_MAX,
  POINTS_STEP,
  pongPoints,
  sectionLimit,
  sectionPoints,
} from './scoring/placeholder.ts'

export interface PersonForm {
  completed: boolean
  /** Дартс: очки за секцию; понг: очки игры, когда соперник не доиграл. */
  points: string
  /** Футбол: баллы за змейку и за ворота. */
  snake: string
  goal: string
  reason: Reason
  comment: string
}

export interface EntryDraft {
  forms: Record<string, PersonForm>
  winner: string | null
  /** Понг: счёт по сетам, [очки первого игрока, очки второго]. */
  sets: [string, string][]
}

export function emptyForm(): PersonForm {
  return {
    completed: true,
    points: '',
    snake: '',
    goal: '',
    reason: 'participant_refused',
    comment: '',
  }
}

export function emptyDraft(people: Person[]): EntryDraft {
  return {
    forms: Object.fromEntries(people.map((p) => [p.code, emptyForm()])),
    winner: null,
    sets: [],
  }
}

export function parseNumber(text: string): number {
  const trimmed = text.trim().replace(',', '.')
  return trimmed === '' ? NaN : Number(trimmed)
}

/** Текст ошибки для очков секции или `null`, если значение подходит (пустое поле — не ошибка). */
export function sectionPointsProblem(text: string, maxPoints: number | null): string | null {
  if (text.trim() === '') return null
  const limit = sectionLimit(maxPoints)
  const value = parseNumber(text)
  if (!Number.isInteger(value) || value < 0 || value > limit) {
    return `Очки за секцию — целое число от 0 до ${limit}`
  }
  return null
}

/** Новое значение поля после нажатия «+» или «−»: в пределах 0…лимит, целыми. */
export function stepPoints(text: string, direction: 1 | -1, maxPoints: number | null): string {
  const current = parseNumber(text)
  const base = Number.isFinite(current) ? Math.round(current) : 0
  const next = Math.min(sectionLimit(maxPoints), Math.max(0, base + direction * POINTS_STEP))
  return String(next)
}

/** Текст ошибки для баллов элемента футбола или `null` (пустое поле — не ошибка). */
export function partProblem(label: string, text: string, max: number): string | null {
  if (text.trim() === '') return null
  const value = parseNumber(text)
  if (!Number.isInteger(value) || value < 0 || value > max) {
    return `${label} — целое число от 0 до ${max}`
  }
  return null
}

/** Футбол: змейка и ворота, очки — их сумма. */
export function footballParts(
  form: PersonForm,
  rules: Rules,
  maxPoints: number | null,
): { points: number; components: Components } {
  const goalMax = rules.goal_balls ?? DEFAULT_RULES.football.goal_balls
  if (form.snake.trim() === '' || form.goal.trim() === '') {
    throw new PayloadError('Введите баллы и за змейку, и за ворота')
  }
  const problem =
    partProblem('Змейка', form.snake, SNAKE_MAX) ?? partProblem('Ворота', form.goal, goalMax)
  if (problem) throw new PayloadError(problem)
  const components = { snake: parseNumber(form.snake), goal: parseNumber(form.goal) }
  const points = components.snake + components.goal
  if (points > sectionLimit(maxPoints)) {
    throw new PayloadError(`Сумма не больше лимита секции: ${sectionLimit(maxPoints)}`)
  }
  return { points, components }
}

/** Дартс и понг (соперник не доиграл): очки участника по форме; бросает PayloadError. */
export function formPoints(
  discipline: Discipline,
  form: PersonForm,
  maxPoints: number | null = null,
): number {
  if (discipline === 'pong') {
    const points = parseNumber(form.points)
    if (!Number.isInteger(points) || points < 0 || points > POINTS_MAX) {
      throw new PayloadError(`Очки — целое число от 0 до ${POINTS_MAX}`)
    }
    return pongPoints(points)
  }
  if (form.points.trim() === '') throw new PayloadError('Введите очки за секцию')
  const problem = sectionPointsProblem(form.points, maxPoints)
  if (problem) throw new PayloadError(problem)
  return sectionPoints(parseNumber(form.points))
}

/** Счёт матча по настройкам; пустые строки в конце — несыгранные сеты. */
export function matchSets(draft: EntryDraft, rules: Rules): SetScore[] {
  const filled = draft.sets.map((set) => set ?? ['', ''])
  let length = filled.length
  while (length > 0 && filled[length - 1]?.every((cell) => cell.trim() === '')) length -= 1
  const sets = filled.slice(0, length).map(([a, b]): SetScore => [parseNumber(a), parseNumber(b)])
  const problem = matchProblem(sets, { ...DEFAULT_RULES.pong, ...rules })
  if (problem) throw new PayloadError(problem)
  return sets
}

function completedEntry(
  discipline: Discipline,
  code: string,
  form: PersonForm,
  maxPoints: number | null,
  rules: Rules,
): EntryInput {
  if (discipline === 'football') {
    return { code, completed: true, ...footballParts(form, rules, maxPoints) }
  }
  return { code, completed: true, points: formPoints(discipline, form, maxPoints) }
}

export function toEntries(
  discipline: Discipline,
  people: Person[],
  draft: EntryDraft,
  maxPoints: number | null = null,
  rules: Rules = {},
): { entries: EntryInput[]; winner: string | null } {
  const forms = people.map((person) => draft.forms[person.code] ?? emptyForm())
  const bothCompleted = forms.every((form) => form.completed)
  const sets = discipline === 'pong' && bothCompleted ? matchSets(draft, rules) : null
  const entries = people.map((person, index): EntryInput => {
    const form = forms[index] ?? emptyForm()
    if (!form.completed) {
      return { code: person.code, completed: false, reason: form.reason, comment: form.comment }
    }
    if (sets) {
      const own = index === 0 ? sets : mirrorSets(sets)
      return { code: person.code, completed: true, points: ownPoints(own), sets: own }
    }
    return completedEntry(discipline, person.code, form, maxPoints, rules)
  })
  const winner = sets ? draft.winner : null
  validateEntries(discipline, entries, winner, maxPoints)
  if (sets && people[setsWinner(sets) ?? 0]?.code !== winner) {
    throw new PayloadError('Победитель не совпадает со счётом по сетам')
  }
  return { entries, winner }
}
