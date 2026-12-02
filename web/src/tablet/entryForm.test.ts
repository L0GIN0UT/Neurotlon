import { describe, expect, test } from 'vitest'
import { emptyForm, footballParts, formPoints, sectionPointsProblem, stepPoints } from './entryForm.ts'
import { PayloadError } from './payload.ts'

const form = (points: string) => ({ ...emptyForm(), points })

describe('sectionPointsProblem', () => {
  test.each(['0', '5', '10', '9.0', ''])('%j is fine for limit 10', (text) => {
    expect(sectionPointsProblem(text, 10)).toBeNull()
  })

  test.each(['-1', '10.5', '11', 'abc', '0.3', '9,5', '1e3'])('%j is refused for limit 10', (text) => {
    expect(sectionPointsProblem(text, 10)).toBe('Очки за секцию — целое число от 0 до 10')
  })

  test('without a known limit the schema ceiling applies', () => {
    expect(sectionPointsProblem('1000', null)).toBeNull()
    expect(sectionPointsProblem('1001', null)).not.toBeNull()
  })
})

describe('stepPoints', () => {
  test('moves by one point inside 0…limit', () => {
    expect(stepPoints('', 1, 10)).toBe('1')
    expect(stepPoints('2', 1, 10)).toBe('3')
    expect(stepPoints('3', -1, 10)).toBe('2')
  })

  test('clamps at both ends', () => {
    expect(stepPoints('0', -1, 10)).toBe('0')
    expect(stepPoints('10', 1, 10)).toBe('10')
    expect(stepPoints('10', 1, 10)).toBe('10')
  })
})

describe('formPoints', () => {
  test('darts and football read the limit', () => {
    expect(formPoints('darts', form('7'), 10)).toBe(7)
    expect(formPoints('darts', form('10'), 10)).toBe(10)
    expect(() => formPoints('darts', form('11'), 10)).toThrow(PayloadError)
    expect(() => formPoints('darts', form(''), 10)).toThrow('Введите очки за секцию')
  })

  test('pong is not limited by it', () => {
    expect(formPoints('pong', form('25'), 10)).toBe(25)
    expect(() => formPoints('pong', form('1001'), null)).toThrow(PayloadError)
  })
})

describe('footballParts', () => {
  const parts = (snake: string, goal: string) => ({ ...emptyForm(), snake, goal })

  test('points are the sum of snake and goal', () => {
    expect(footballParts(parts('5', '3'), {}, 8)).toEqual({ points: 8, components: { snake: 5, goal: 3 } })
    expect(footballParts(parts('0', '0'), {}, 8).points).toBe(0)
  })

  test.each([
    ['', '1', 'Введите баллы и за змейку, и за ворота'],
    ['6', '0', 'Змейка — целое число от 0 до 5'],
    ['1', '4', 'Ворота — целое число от 0 до 3'],
    ['1.5', '0', 'Змейка — целое число от 0 до 5'],
  ])('%j and %j are refused', (snake, goal, text) => {
    expect(() => footballParts(parts(snake, goal), {}, 8)).toThrow(text)
  })

  test('the section limit set by the admin still applies', () => {
    expect(() => footballParts(parts('5', '3'), {}, 6)).toThrow('Сумма не больше лимита секции: 6')
  })
})
