import { DEFAULT_RULES, GOAL_MAX, SETS_MAX } from '../../shared/rules.ts'
import type { Rules } from '../../shared/rules.ts'
import type { Discipline } from '../../shared/types.ts'
import type { DisciplineSettings } from '../api.ts'

export type NumberRule = 'points_to_win' | 'sets' | 'throws' | 'goal_balls' | 'element_limit_s'

export interface NumberSpec {
  id: NumberRule
  label: string
  unit: string
  min: number
  max: number
  odd?: boolean
}

export const NUMBER_RULES: Record<Discipline, NumberSpec[]> = {
  pong: [
    { id: 'points_to_win', label: 'Очков в сете', unit: 'нечёт.', min: 3, max: 21, odd: true },
    { id: 'sets', label: 'Сетов в матче', unit: 'нечёт.', min: 1, max: SETS_MAX, odd: true },
  ],
  darts: [{ id: 'throws', label: 'Бросков', unit: 'шт.', min: 1, max: 10 }],
  football: [
    { id: 'goal_balls', label: 'Ударов по воротам', unit: 'шт.', min: 1, max: GOAL_MAX },
    { id: 'element_limit_s', label: 'Время на элемент', unit: 'с', min: 30, max: 300 },
  ],
}

export interface RuleDraft {
  numbers: Partial<Record<NumberRule, string>>
  singleSensor: boolean
}

function current(discipline: DisciplineSettings): Rules {
  return { ...DEFAULT_RULES[discipline.code], ...discipline.rules }
}

export function ruleDraft(discipline: DisciplineSettings): RuleDraft {
  const rules = current(discipline)
  return {
    numbers: Object.fromEntries(
      NUMBER_RULES[discipline.code].map((spec) => [spec.id, String(rules[spec.id])]),
    ),
    singleSensor: rules.single_sensor ?? false,
  }
}

export function rulesProblem(code: Discipline, draft: RuleDraft): string | null {
  for (const spec of NUMBER_RULES[code]) {
    const value = Number(draft.numbers[spec.id])
    const fits = Number.isInteger(value) && value >= spec.min && value <= spec.max
    if (!fits || (spec.odd && value % 2 === 0)) {
      return `${spec.label}: ${spec.odd ? 'нечётное' : 'целое'} число от ${spec.min} до ${spec.max}`
    }
  }
  return null
}

/** Только изменённые поля правил; null — правила не менялись. Черновик должен быть проверен. */
export function changedRules(discipline: DisciplineSettings, draft: RuleDraft): Rules | null {
  const rules = current(discipline)
  const changes: Rules = {}
  for (const spec of NUMBER_RULES[discipline.code]) {
    const value = Number(draft.numbers[spec.id])
    if (value !== rules[spec.id]) changes[spec.id] = value
  }
  if (discipline.code === 'football' && draft.singleSensor !== rules.single_sensor) {
    changes.single_sensor = draft.singleSensor
  }
  return Object.keys(changes).length > 0 ? changes : null
}
