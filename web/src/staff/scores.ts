// Баллы участника в списке админки: по результатам секций, ничего не хранится отдельно.
import { DISCIPLINES } from '../shared/types.ts'
import type { Discipline, Section } from '../shared/types.ts'
import { formatSets } from '../shared/rules.ts'
import type { StoredResult } from './api.ts'
import { AWAITING_TECHNICAL, SIMPLIFIED_EEG, lacksComponents } from './resultPatch.ts'

export const SECTIONS: Section[] = ['bci', 'physical']

export interface Cell {
  /** Текст ячейки; `—` — результата нет. */
  text: string
  /** Пояснение к ячейке (всплывающая подсказка). */
  title?: string
  /** Пометка текстом для скринридера: цвета и подсказки ему не слышны. */
  note?: string
  tone: 'none' | 'good' | 'warn'
}

type Key = `${string}|${Discipline}|${Section}`
const keyOf = (code: string, discipline: Discipline, section: Section): Key =>
  `${code}|${discipline}|${section}`

/** Результаты по участнику, дисциплине и секции: аннулированные не считаются, из нескольких берём последний. */
export function indexResults(items: StoredResult[]): Map<Key, StoredResult> {
  const map = new Map<Key, StoredResult>()
  for (const item of items) {
    if (item.voided) continue
    const key = keyOf(item.participant_code, item.discipline, item.section)
    const known = map.get(key)
    if (!known || known.finished_at < item.finished_at) map.set(key, item)
  }
  return map
}

/**
 * Дартс и футбол: «баллы из лимита секции». Понг: очки здесь счёт матча без предела, поэтому
 * «счёт и победа или поражение».
 */
export function scoreCell(
  results: Map<Key, StoredResult>,
  code: string,
  discipline: Discipline,
  section: Section,
  limit: number | undefined,
): Cell {
  const result = results.get(keyOf(code, discipline, section))
  if (!result) return { text: '—', tone: 'none' }
  const cell = resultCell(result, limit)
  return result.eeg_scale ? markSimplified(cell) : cell
}

/** Пометка упрощённой шкалы поверх обычной ячейки: коротко в тексте, полностью в подсказке. */
function markSimplified(cell: Cell): Cell {
  const join = (text: string | undefined) => (text ? `${text}. ${SIMPLIFIED_EEG}` : SIMPLIFIED_EEG)
  return { ...cell, text: `${cell.text} · упрощ.`, title: join(cell.title), note: join(cell.note) }
}

function resultCell(result: StoredResult, limit: number | undefined): Cell {
  const { discipline } = result
  if (result.outcome === 'not_completed') {
    return { text: 'не пройдено', tone: 'warn', title: result.comment ?? undefined }
  }
  const points = result.points ?? 0
  if (discipline === 'pong' && result.awaiting_technical_win) {
    const note = 'Победа ждёт технической победы: пока не засчитана'
    return { text: `${points} · ${AWAITING_TECHNICAL}`, tone: 'warn', title: note, note }
  }
  if (discipline === 'pong') {
    const verdict = result.wins === 1 ? 'победа' : result.wins === 0 ? 'поражение' : ''
    return {
      text: verdict ? `${points} · ${verdict}` : String(points),
      tone: result.wins === 1 ? 'good' : 'none',
      title: result.sets ? `Счёт по сетам: ${formatSets(result.sets)}` : 'Счёт матча',
    }
  }
  const text = limit === undefined ? String(points) : `${points} из ${limit}`
  if (lacksComponents(result)) {
    const note = 'Нет разбивки змейка/ворота: не входит в командное K'
    return { text, tone: 'warn', title: note, note }
  }
  const parts = result.components
  return {
    text,
    tone: 'none',
    ...(parts ? { title: `Змейка ${parts.snake}, ворота ${parts.goal}` } : {}),
  }
}

export { DISCIPLINES }
