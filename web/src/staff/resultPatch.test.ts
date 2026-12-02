import { describe, expect, test } from 'vitest'
import type { StoredResult } from './api.ts'
import { buildPatch, describeResult, draftOf, pointsLimit } from './resultPatch.ts'

function row(extra: Partial<StoredResult> = {}): StoredResult {
  return {
    id: 1,
    session_id: 's',
    participant_code: 'NT01',
    discipline: 'darts',
    section: 'bci',
    outcome: 'completed',
    points: 40,
    wins: null,
    reason: null,
    comment: null,
    status: 'confirmed',
    source: 'station',
    finished_at: '2027-01-01T09:00:00Z',
    version: 1,
    voided: false,
    ...extra,
  }
}

describe('buildPatch', () => {
  test('причина обязательна и не длиннее 200 символов', () => {
    const base = row()
    expect(buildPatch(base, { ...draftOf(base), points: '41' })).toEqual({
      error: 'Укажите причину исправления',
    })
    expect(buildPatch(base, { ...draftOf(base), points: '41', changeReason: '   ' })).toEqual({
      error: 'Укажите причину исправления',
    })
    expect(
      'error' in buildPatch(base, { ...draftOf(base), points: '41', changeReason: 'x'.repeat(201) }),
    ).toBe(true)
  })

  test('в тело попадают только изменённые поля', () => {
    const base = row()
    expect(buildPatch(base, { ...draftOf(base), points: '45', changeReason: ' пересчёт ' })).toEqual({
      patch: { points: 45, change_reason: 'пересчёт' },
    })
  })

  test('без изменений — ошибка', () => {
    const base = row()
    expect(buildPatch(base, { ...draftOf(base), changeReason: 'зачем' })).toEqual({
      error: 'Нет изменений',
    })
  })

  test('очки: число от 0 до 1000', () => {
    const base = row()
    for (const points of ['', 'abc', '-1', '1001']) {
      expect(buildPatch(base, { ...draftOf(base), points, changeReason: 'r' })).toEqual({
        error: 'Очки — целое число от 0 до 1000',
      })
    }
  })

  test('переход в «не пройдено» отправляет исход и причину', () => {
    const base = row()
    const draft = { ...draftOf(base), outcome: 'not_completed' as const, changeReason: 'r' }
    expect(buildPatch(base, draft)).toEqual({ error: 'Выберите причину «не пройдено»' })
    expect(buildPatch(base, { ...draft, reason: 'health' })).toEqual({
      patch: { outcome: 'not_completed', reason: 'health', change_reason: 'r' },
    })
  })

  test('возврат в «пройдено» отправляет исход и очки', () => {
    const base = row({ outcome: 'not_completed', points: null, reason: 'health' })
    const draft = { ...draftOf(base), outcome: 'completed' as const, points: '0', changeReason: 'r' }
    expect(buildPatch(base, draft)).toEqual({
      patch: { outcome: 'completed', points: 0, change_reason: 'r' },
    })
  })

  test('победы только для понга', () => {
    const pong = row({ discipline: 'pong', wins: 0, points: 7 })
    expect(buildPatch(pong, { ...draftOf(pong), wins: '1', changeReason: 'r' })).toEqual({
      patch: { wins: 1, change_reason: 'r' },
    })
    // победитель остаётся победителем: wins не отправляется
    const winner = row({ discipline: 'pong', wins: 1, points: 7 })
    expect(buildPatch(winner, { ...draftOf(winner), points: '8', changeReason: 'r' })).toEqual({
      patch: { points: 8, change_reason: 'r' },
    })
    const darts = row()
    expect(buildPatch(darts, { ...draftOf(darts), wins: '1', changeReason: 'r' })).toEqual({
      error: 'Нет изменений',
    })
  })

  test('комментарий можно очистить', () => {
    const base = row({ comment: 'старый' })
    expect(buildPatch(base, { ...draftOf(base), comment: ' ', changeReason: 'r' })).toEqual({
      patch: { comment: null, change_reason: 'r' },
    })
  })
})

describe('describeResult', () => {
  test('очки и победы', () => {
    expect(describeResult(row({ discipline: 'pong', wins: 1, points: 11 }))).toBe(
      'NT01 · Понг · BCI: очки 11, побед 1',
    )
  })

  test('не пройдено с причиной', () => {
    expect(describeResult(row({ outcome: 'not_completed', points: null, reason: 'equipment' }))).toBe(
      'NT01 · Дартс · BCI: не пройдено (Неисправность оборудования)',
    )
  })
})

describe('лимит очков за секцию', () => {
  test('очки выше лимита отклоняются с понятным текстом, ровно лимит проходит', () => {
    const base = row({ points: 5 })
    const draft = { ...draftOf(base), changeReason: 'r' }
    expect(buildPatch(base, { ...draft, points: '11' }, 10)).toEqual({
      error: 'Очки — целое число от 0 до 10',
    })
    expect(buildPatch(base, { ...draft, points: '10' }, 10)).toEqual({
      patch: { points: 10, change_reason: 'r' },
    })
  })

  test('дробные очки отклоняются', () => {
    const base = row({ points: 5 })
    const draft = { ...draftOf(base), changeReason: 'r' }
    expect(buildPatch(base, { ...draft, points: '4.5' }, 10)).toEqual({
      error: 'Очки — целое число от 0 до 10',
    })
  })

  test('без известного лимита действует потолок схемы 1000', () => {
    const base = row({ points: 5 })
    const draft = { ...draftOf(base), changeReason: 'r' }
    expect('patch' in buildPatch(base, { ...draft, points: '900' })).toBe(true)
    expect(buildPatch(base, { ...draft, points: '1001' })).toEqual({
      error: 'Очки — целое число от 0 до 1000',
    })
  })

  test('понг лимитом секции не ограничен', () => {
    const pong = row({ discipline: 'pong', points: 5, wins: 0 })
    expect(pointsLimit(pong, 10)).toBe(1000)
    const draft = { ...draftOf(pong), points: '50', changeReason: 'r' }
    expect(buildPatch(pong, draft, 10)).toEqual({ patch: { points: 50, change_reason: 'r' } })
  })
})

describe('футбол: змейка и ворота', () => {
  const football = row({ discipline: 'football', points: 6, components: { snake: 4, goal: 2 } })

  test('меняется разбивка, очки считает сервер', () => {
    const draft = { ...draftOf(football), goal: '3', changeReason: 'r' }
    expect(buildPatch(football, draft, 8, 3)).toEqual({
      patch: { components: { snake: 4, goal: 3 }, change_reason: 'r' },
    })
  })

  test.each([
    [{ snake: '6' }, 'Змейка — целое число от 0 до 5'],
    [{ goal: '4' }, 'Ворота — целое число от 0 до 3'],
    [{ goal: '' }, 'Ворота — целое число от 0 до 3'],
    [{ snake: '', goal: '' }, 'Змейка — целое число от 0 до 5'],
    [{}, 'Нет изменений'],
  ])('%j: %s', (change, error) => {
    expect(buildPatch(football, { ...draftOf(football), ...change, changeReason: 'r' }, 8, 3)).toEqual({
      error,
    })
  })

  test('старому результату можно добавить разбивку или поправить очки', () => {
    const old = row({ discipline: 'football', points: 9 })
    expect(buildPatch(old, { ...draftOf(old), points: '7', changeReason: 'r' }, 10)).toEqual({
      patch: { points: 7, change_reason: 'r' },
    })
    expect(buildPatch(old, { ...draftOf(old), snake: '5', goal: '1', changeReason: 'r' }, 8, 3)).toEqual({
      patch: { components: { snake: 5, goal: 1 }, change_reason: 'r' },
    })
  })
})

describe('понг по сетам', () => {
  const pong = row({
    discipline: 'pong',
    points: 8,
    wins: 1,
    sets: [[5, 3], [3, 1]],
    match_finished: true,
  })

  test('меняются только сеты', () => {
    const draft = { ...draftOf(pong), sets: [['3', '5']] as [string, string][], changeReason: 'r' }
    expect(buildPatch(pong, draft)).toEqual({ patch: { sets: [[3, 5]], change_reason: 'r' } })
  })

  test('равенство по сетам и пустые поля отклоняются', () => {
    const base = { ...draftOf(pong), changeReason: 'r' }
    expect(buildPatch(pong, { ...base, sets: [['5', '1'], ['1', '5']] })).toEqual({
      error: 'По сетам поровну: у матча должен быть победитель',
    })
    expect(buildPatch(pong, { ...base, sets: [['5', '']] })).toEqual({
      error: 'Сет 1: два целых числа от 0 до 99',
    })
  })

  test('комментарий не трогает счёт', () => {
    expect(buildPatch(pong, { ...draftOf(pong), comment: 'ok', changeReason: 'r' })).toEqual({
      patch: { comment: 'ok', change_reason: 'r' },
    })
  })

  test('описание результата с разбивкой и сетами', () => {
    expect(describeResult(pong)).toBe('NT01 · Понг · BCI: очки 8, побед 1, сеты 5:3, 3:1')
    expect(
      describeResult(row({ discipline: 'football', points: 6, components: { snake: 4, goal: 2 } })),
    ).toBe('NT01 · Футбол · BCI: очки 6 (змейка 4, ворота 2)')
  })
})

describe('лимиты и неизменённые значения', () => {
  test('комментарий старого результата выше нового лимита проходит', () => {
    const darts = row({ points: 400 })
    expect(buildPatch(darts, { ...draftOf(darts), comment: 'ok', changeReason: 'r' }, 180)).toEqual({
      patch: { comment: 'ok', change_reason: 'r' },
    })
  })

  test('разбивка выше нынешних настроек не мешает править комментарий', () => {
    const football = row({ discipline: 'football', points: 10, components: { snake: 5, goal: 5 } })
    const draft = { ...draftOf(football), comment: 'ok', changeReason: 'r' }
    expect(buildPatch(football, draft, 8, 3)).toEqual({ patch: { comment: 'ok', change_reason: 'r' } })
    expect(buildPatch(football, { ...draft, snake: '4' }, 8, 3)).toEqual({
      error: 'Ворота — целое число от 0 до 3',
    })
  })

  test('при смене исхода лимит проверяется', () => {
    const skipped = row({ outcome: 'not_completed', points: null, reason: 'health' })
    const draft = { ...draftOf(skipped), outcome: 'completed' as const, points: '400', changeReason: 'r' }
    expect(buildPatch(skipped, draft, 180)).toEqual({ error: 'Очки — целое число от 0 до 180' })
  })
})

describe('ничья по сетам', () => {
  const walkover = row({ discipline: 'pong', points: 6, wins: 1, sets: [[5, 1], [1, 5]], match_finished: false })

  test('комментарий прерванного матча с равными сетами проходит', () => {
    expect(buildPatch(walkover, { ...draftOf(walkover), comment: 'ok', changeReason: 'r' })).toEqual({
      patch: { comment: 'ok', change_reason: 'r' },
    })
  })

  test('равные сеты прерванного матча можно записать', () => {
    const draft = { ...draftOf(walkover), sets: [['5', '2'], ['2', '5']] as [string, string][], changeReason: 'r' }
    expect(buildPatch(walkover, draft)).toEqual({ patch: { sets: [[5, 2], [2, 5]], change_reason: 'r' } })
  })

  test('нетронутые равные сеты доигранного матча не мешают комментарию', () => {
    const finished = { ...walkover, match_finished: true }
    expect('patch' in buildPatch(finished, { ...draftOf(finished), comment: 'ok', changeReason: 'r' })).toBe(true)
  })
})
