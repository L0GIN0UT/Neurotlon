// Настройки правил и подробности результата: повторяют shared/openapi.yaml (PongRules, DartsRules,
// FootballRules, ResultComponents, ResultSets). Правила дисциплин — docs/rules.md.

export interface PongRules {
  points_to_win: number
  sets: number
}

export interface DartsRules {
  throws: number
}

export interface FootballRules {
  goal_balls: number
  element_limit_s: number
  single_sensor: boolean
}

/** Настройки одной дисциплины: сервер присылает только поля своей. */
export type Rules = Partial<PongRules & DartsRules & FootballRules>

export const DEFAULT_RULES = {
  pong: { points_to_win: 5, sets: 1 },
  darts: { throws: 3 },
  football: { goal_balls: 3, element_limit_s: 90, single_sensor: false },
} satisfies { pong: PongRules; darts: DartsRules; football: FootballRules }

/** Конусов в змейке. */
export const SNAKE_MAX = 5
/** Наибольшие значения схемы: ударов по воротам, сетов, очков в сете. */
export const GOAL_MAX = 10
export const SETS_MAX = 9
export const SET_POINTS_MAX = 99

export interface Components {
  snake: number
  goal: number
}

/** Счёт сета: свои очки и очки соперника. */
export type SetScore = [number, number]

export function mirrorSets(sets: readonly SetScore[]): SetScore[] {
  return sets.map(([own, other]) => [other, own])
}

export function ownPoints(sets: readonly SetScore[]): number {
  return sets.reduce((sum, [own]) => sum + own, 0)
}

/** 0 — матч выиграл первый, 1 — второй, null — по сетам поровну. */
export function setsWinner(sets: readonly SetScore[]): 0 | 1 | null {
  const lead = sets.reduce((sum, [a, b]) => sum + Math.sign(a - b), 0)
  if (lead === 0) return null
  return lead > 0 ? 0 : 1
}

export function formatSets(sets: readonly (readonly number[])[]): string {
  return sets.map((set) => set.join(':')).join(', ')
}

/** Почему счёт не подходит под настройки матча, или null. */
export function matchProblem(sets: readonly SetScore[], rules: PongRules): string | null {
  if (sets.length === 0) return 'Введите счёт по сетам'
  const target = rules.points_to_win
  const needed = (rules.sets + 1) / 2
  const won: [number, number] = [0, 0]
  for (const [index, set] of sets.entries()) {
    if (won[0] === needed || won[1] === needed) return 'Матч закончился раньше: лишние сеты уберите'
    const high = Math.max(...set)
    const low = Math.min(...set)
    if (!set.every(Number.isInteger) || high !== target || low < 0 || low >= target) {
      return `Сет ${index + 1}: у победителя сета ровно ${target}, у соперника меньше`
    }
    won[set[0] > set[1] ? 0 : 1] += 1
  }
  if (won[0] !== needed && won[1] !== needed) {
    return `Матч не закончен: для победы нужно выиграть сетов: ${needed}`
  }
  return null
}
