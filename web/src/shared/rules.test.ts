import { describe, expect, test } from 'vitest'
import { DEFAULT_RULES, formatSets, matchProblem, mirrorSets, setsWinner } from './rules.ts'
import type { SetScore } from './rules.ts'

describe('настройки по умолчанию (shared/openapi.yaml)', () => {
  test('понг: 1 сет до 5, дартс: 3 броска, футбол: 3 удара и 90 с', () => {
    expect(DEFAULT_RULES).toEqual({
      pong: { points_to_win: 5, sets: 1 },
      darts: { throws: 3 },
      football: { goal_balls: 3, element_limit_s: 90, single_sensor: false },
    })
  })
})

describe('счёт матча понга по сетам', () => {
  const rules = { points_to_win: 5, sets: 3 }

  test.each<[string, SetScore[]]>([
    ['два сета подряд', [[5, 3], [5, 0]]],
    ['решающий третий', [[5, 4], [4, 5], [2, 5]]],
  ])('%s: матч закончен', (_name, sets) => {
    expect(matchProblem(sets, rules)).toBeNull()
  })

  test.each<[SetScore[], string]>([
    [[], 'Введите счёт по сетам'],
    [[[5, 5]], 'Сет 1: у победителя сета ровно 5, у соперника меньше'],
    [[[6, 4]], 'Сет 1: у победителя сета ровно 5, у соперника меньше'],
    [[[4, 3]], 'Сет 1: у победителя сета ровно 5, у соперника меньше'],
    [[[5, -1]], 'Сет 1: у победителя сета ровно 5, у соперника меньше'],
    [[[5, 1.5]], 'Сет 1: у победителя сета ровно 5, у соперника меньше'],
    [[[5, NaN]], 'Сет 1: у победителя сета ровно 5, у соперника меньше'],
    [[[5, 1], [1, 5]], 'Матч не закончен: для победы нужно выиграть сетов: 2'],
    [[[5, 1], [5, 1], [5, 1]], 'Матч закончился раньше: лишние сеты уберите'],
  ])('%j: отклоняется', (sets, text) => {
    expect(matchProblem(sets, rules)).toBe(text)
  })

  test('победитель, зеркальный счёт и запись', () => {
    const sets: SetScore[] = [[5, 3], [3, 5], [5, 2]]
    expect(setsWinner(sets)).toBe(0)
    expect(setsWinner(mirrorSets(sets))).toBe(1)
    expect(setsWinner([[5, 1], [1, 5]])).toBeNull()
    expect(mirrorSets(sets)).toEqual([[3, 5], [5, 3], [2, 5]])
    expect(formatSets(sets)).toBe('5:3, 3:5, 5:2')
  })
})
