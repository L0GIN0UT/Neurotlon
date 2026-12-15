// Посадка электродов повязки: чистые функции для схемы головы и подсказки волонтёру.
// Значения приходят от моста (shared/bridge-protocol.md, «Посадка электродов»).
import * as t from './texts.ts'
import type { ElectrodeName, ElectrodeQuality, ElectrodeView } from './types.ts'

/** Порядок в подсказке: сначала задние, по ним идёт калибровка. */
export const ELECTRODE_ORDER: readonly ElectrodeName[] = ['O1', 'O2', 'Fp1', 'Fp2', 'T3', 'T4']
const BACK: readonly ElectrodeName[] = ['O1', 'O2']

/** Центры электродов: радиус обода 91 при голове радиуса 100. */
export const PLACES: Record<ElectrodeName, readonly [x: number, y: number]> = {
  Fp1: [-45.5, -78.8],
  Fp2: [45.5, -78.8],
  T3: [-91, 0],
  T4: [91, 0],
  O1: [-45.5, 78.8],
  O2: [45.5, 78.8],
}

export function qualityOf(electrodes: readonly ElectrodeView[], name: ElectrodeName): ElectrodeQuality {
  return electrodes.find((e) => e.name === name)?.quality ?? 'none'
}

/** Плохой задний электрод: повод предупредить перед калибровкой. */
export function badBack(electrodes: readonly ElectrodeView[]): boolean {
  return BACK.some((name) => qualityOf(electrodes, name) === 'bad')
}

/** Одна короткая строка рядом со схемой: что поправить. */
export function contactLine(electrodes: readonly ElectrodeView[]): string {
  const texts = t.CONTACT.short
  const rated = ELECTRODE_ORDER.map((name) => qualityOf(electrodes, name))
  if (rated.every((q) => q === 'bad')) return texts.allBad
  const wrong = ELECTRODE_ORDER.filter((name) => {
    const quality = qualityOf(electrodes, name)
    return quality === 'bad' || quality === 'unstable'
  })
  if (wrong.length > 0) return texts.fix(wrong.map((name) => texts.places[name]).join(', '))
  return rated.includes('none') ? texts.noData : texts.allGood
}
