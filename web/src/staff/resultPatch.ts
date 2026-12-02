import { DISCIPLINE_NAMES, REASON_TEXTS, SECTION_NAMES } from '../shared/messages.ts'
import { GOAL_MAX, SET_POINTS_MAX, SNAKE_MAX, formatSets, setsWinner } from '../shared/rules.ts'
import type { SetScore } from '../shared/rules.ts'
import type { Reason } from '../shared/types.ts'
import type { ResultPatch, StoredResult } from './api.ts'

export const MAX_CHANGE_REASON = 200

export interface ResultDraft {
  outcome: 'completed' | 'not_completed'
  points: string
  /** Футбол: баллы за змейку и за ворота. */
  snake: string
  goal: string
  /** Понг: [свои очки, очки соперника] по сетам. */
  sets: [string, string][]
  wins: '' | '0' | '1'
  reason: Reason | ''
  comment: string
  changeReason: string
}

export function draftOf(row: StoredResult): ResultDraft {
  return {
    outcome: row.outcome,
    points: row.points === null ? '' : String(row.points),
    snake: row.components ? String(row.components.snake) : '',
    goal: row.components ? String(row.components.goal) : '',
    sets: (row.sets ?? []).map(([a, b]): [string, string] => [String(a), String(b)]),
    wins: row.wins === null ? '' : (String(row.wins) as '0' | '1'),
    reason: row.reason ?? '',
    comment: row.comment ?? '',
    changeReason: '',
  }
}

export type PatchResult = { patch: ResultPatch } | { error: string }

/** Тело PATCH /results/{id}: только изменённые поля и обязательная причина. */
export const POINTS_CEILING = 1000

/** Верхняя граница очков: лимит дисциплины для дартса и футбола, иначе потолок схемы. */
export function pointsLimit(row: StoredResult, maxPoints: number | null | undefined): number {
  return row.discipline === 'pong' ? POINTS_CEILING : (maxPoints ?? POINTS_CEILING)
}

function whole(text: string, max: number): number | null {
  const value = Number(text)
  return text.trim() !== '' && Number.isInteger(value) && value >= 0 && value <= max ? value : null
}

/** Изменённые поля «пройдено» в `patch`, текст ошибки или null. */
type Completed = (patch: ResultPatch) => string | null

function pointsFields(row: StoredResult, draft: ResultDraft, maxPoints: number | null): Completed {
  return (patch) => {
    // лимит проверяется только у новых значений: старый результат может быть выше него
    const changed =
      draft.outcome !== row.outcome ||
      draft.points.trim() === '' ||
      Number(draft.points) !== row.points
    if (changed) {
      const limit = pointsLimit(row, maxPoints)
      const points = whole(draft.points, limit)
      if (points === null) return `Очки — целое число от 0 до ${limit}`
      patch.points = points
    }
    // Победителя можно только назначить: второму игроку сервер сам ставит 0.
    if (row.discipline === 'pong' && draft.wins === '1' && (patch.outcome || row.wins !== 1)) {
      patch.wins = 1
    }
    return null
  }
}

/** Футбол с разбивкой: очки сервер считает сам как сумму змейки и ворот. */
function componentFields(
  row: StoredResult,
  draft: ResultDraft,
  maxPoints: number | null,
  goalBalls: number | null,
): Completed {
  return (patch) => {
    const old = row.components
    const same =
      draft.outcome === row.outcome &&
      draft.snake.trim() !== '' &&
      draft.goal.trim() !== '' &&
      Number(draft.snake) === old?.snake &&
      Number(draft.goal) === old.goal
    // нетронутая разбивка не проверяется по нынешним настройкам
    if (same) return null
    const goalMax = goalBalls ?? GOAL_MAX
    const snake = whole(draft.snake, SNAKE_MAX)
    const goal = whole(draft.goal, goalMax)
    if (snake === null) return `Змейка — целое число от 0 до ${SNAKE_MAX}`
    if (goal === null) return `Ворота — целое число от 0 до ${goalMax}`
    const limit = pointsLimit(row, maxPoints)
    if (snake + goal > limit) return `Сумма не больше лимита секции: ${limit}`
    patch.components = { snake, goal }
    return null
  }
}

/** Понг по сетам: очки и победитель следуют из счёта, соперника сервер правит зеркально. */
function setFields(row: StoredResult, draft: ResultDraft): Completed {
  return (patch) => {
    const sets: SetScore[] = []
    for (const [index, [own, other]] of draft.sets.entries()) {
      const a = whole(own, SET_POINTS_MAX)
      const b = whole(other, SET_POINTS_MAX)
      if (a === null || b === null) return `Сет ${index + 1}: два целых числа от 0 до ${SET_POINTS_MAX}`
      sets.push([a, b])
    }
    const changed = draft.outcome !== row.outcome || formatSets(sets) !== formatSets(row.sets ?? [])
    if (!changed) return null
    // у прерванного матча по сетам может быть поровну: победителя решает не счёт
    if (row.match_finished && setsWinner(sets) === null) {
      return 'По сетам поровну: у матча должен быть победитель'
    }
    patch.sets = sets
    return null
  }
}

function completedFields(
  row: StoredResult,
  draft: ResultDraft,
  maxPoints: number | null,
  goalBalls: number | null,
): Completed {
  if (row.discipline === 'football') {
    const split = draft.snake.trim() !== '' || draft.goal.trim() !== '' || row.components
    if (split) return componentFields(row, draft, maxPoints, goalBalls)
  }
  if (row.discipline === 'pong' && (draft.sets.length > 0 || row.sets)) return setFields(row, draft)
  return pointsFields(row, draft, maxPoints)
}

export function buildPatch(
  row: StoredResult,
  draft: ResultDraft,
  maxPoints: number | null = null,
  goalBalls: number | null = null,
): PatchResult {
  const changeReason = draft.changeReason.trim()
  if (changeReason === '') return { error: 'Укажите причину исправления' }
  if (changeReason.length > MAX_CHANGE_REASON) return { error: 'Причина длиннее 200 символов' }

  const patch: ResultPatch = { change_reason: changeReason }
  const switched = draft.outcome !== row.outcome
  if (switched) patch.outcome = draft.outcome

  if (draft.outcome === 'completed') {
    const error = completedFields(row, draft, maxPoints, goalBalls)(patch)
    if (error) return { error }
  } else {
    if (draft.reason === '') return { error: 'Выберите причину «не пройдено»' }
    if (switched || draft.reason !== row.reason) patch.reason = draft.reason
  }

  const comment = draft.comment.trim()
  if (comment !== (row.comment ?? '')) patch.comment = comment === '' ? null : comment
  return Object.keys(patch).length > 1 ? { patch } : { error: 'Нет изменений' }
}

/** При приёме счёт по сетам не совпал с настройками понга. */
export function setsOffRules(row: StoredResult): boolean {
  return row.warnings?.includes('sets_off_rules') ?? false
}

/** Футбольный результат без разбивки: в командное K он не входит. */
export function lacksComponents(row: StoredResult): boolean {
  return row.discipline === 'football' && row.outcome === 'completed' && !row.components
}

export const AWAITING_TECHNICAL = 'ждёт технической победы'

export const SIMPLIFIED_EEG = 'ЭЭГ: упрощённая шкала'
export const SIMPLIFIED_EEG_HINT =
  'Задача на сосредоточение при калибровке не прошла, волонтёр разрешил шкалу по покою (относительная альфа). Очки засчитываются как обычно; на табло и в экспорте пометки нет.'

/** «очки 6 (змейка 4, ворота 2)», «очки 13, побед 1, сеты 5:3, 3:5, 5:2». */
export function describeScore(
  row: Pick<
    StoredResult,
    'points' | 'wins' | 'components' | 'sets' | 'technical_win' | 'awaiting_technical_win'
  >,
): string {
  const wins = row.wins === null ? '' : `, побед ${row.wins}`
  const parts = row.components
    ? ` (змейка ${row.components.snake}, ворота ${row.components.goal})`
    : ''
  const sets = row.sets ? `, сеты ${formatSets(row.sets)}` : ''
  const technical = row.technical_win ? ', техническая победа' : ''
  const waiting = row.awaiting_technical_win ? `, ${AWAITING_TECHNICAL}` : ''
  return `очки ${row.points ?? 0}${parts}${wins}${sets}${technical}${waiting}`
}

export function describeResult(row: StoredResult): string {
  const what =
    row.outcome === 'completed'
      ? describeScore(row)
      : `не пройдено (${row.reason ? REASON_TEXTS[row.reason] : '—'})`
  return `${row.participant_code} · ${DISCIPLINE_NAMES[row.discipline]} · ${SECTION_NAMES[row.section]}: ${what}`
}
