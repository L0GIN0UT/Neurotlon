// Посадка электродов повязки: чистые функции для схемы головы и подсказок волонтёру.
// Значения приходят от моста (shared/bridge-protocol.md, «Посадка электродов»).
import * as t from './texts.ts'
import type { ElectrodeName, ElectrodeQuality, ElectrodeView } from './types.ts'

/** Затылочные первыми: по ним идёт калибровка. */
export const ELECTRODE_ORDER: readonly ElectrodeName[] = ['O1', 'O2', 'T3', 'T4']
const BACK: readonly ElectrodeName[] = ['O1', 'O2']
const MAX_HINTS = 2
const RANK: Record<ElectrodeQuality, number> = { bad: 2, unstable: 1, good: 0, none: 0 }

export function qualityOf(electrodes: readonly ElectrodeView[], name: ElectrodeName): ElectrodeQuality {
  return electrodes.find((e) => e.name === name)?.quality ?? 'none'
}

/** Плохой затылочный электрод: повод предупредить перед калибровкой. */
export function badBack(electrodes: readonly ElectrodeView[]): boolean {
  return BACK.some((name) => qualityOf(electrodes, name) === 'bad')
}

function hint(e: ElectrodeView): string {
  const texts = t.CONTACT.fix
  const place = t.CONTACT.place[e.name]
  return texts[e.reason ?? 'mains'](place)
}

/** Короткая строка для настройки стенда: что поправить, без разбора причин. */
export function contactLine(electrodes: readonly ElectrodeView[]): string {
  const texts = t.CONTACT.short
  const rated = ELECTRODE_ORDER.map((name) => qualityOf(electrodes, name))
  if (rated.every((q) => q === 'bad')) return texts.allBad
  const wrong = ELECTRODE_ORDER.filter((name) => RANK[qualityOf(electrodes, name)] > 0)
  if (wrong.length > 0) return texts.fix(wrong.map((name) => texts.places[name]).join(', '))
  return rated.includes('none') ? texts.noData : texts.allGood
}

/** Что поправить: не больше двух строк, сначала плохие, среди равных затылочные. */
export function contactHints(electrodes: readonly ElectrodeView[]): string[] {
  const rated = ELECTRODE_ORDER.map((name) => qualityOf(electrodes, name))
  if (rated.every((q) => q === 'none')) return [t.CONTACT.noData]
  if (rated.every((q) => q === 'bad')) return [t.CONTACT.allBad]
  const wrong = ELECTRODE_ORDER.flatMap((name) => electrodes.filter((e) => e.name === name && RANK[e.quality] > 0)).sort(
    (a, b) => RANK[b.quality] - RANK[a.quality],
  )
  if (wrong.length > 0) return wrong.slice(0, MAX_HINTS).map(hint)
  return [rated.includes('none') ? t.CONTACT.noData : t.CONTACT.allGood]
}
