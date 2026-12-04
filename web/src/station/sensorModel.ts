import * as t from './texts.ts'
import type { SensorEntry } from './types.ts'

/** Делений приёма из четырёх: пороги для Bluetooth-RSSI в комнате. */
export function rssiBars(rssi: number | null): number {
  if (rssi === null) return 0
  if (rssi >= -55) return 4
  if (rssi >= -65) return 3
  if (rssi >= -75) return 2
  return 1
}

/** Замечание волонтёру о потоке датчика (`title`: ЭМГ или ЭЭГ); `null`: всё в порядке или значение незнакомо. */
export function signalWarning(
  quality: string | null | undefined,
  delivery: number | null | undefined,
  title = 'ЭМГ',
  gaveUp = false,
): string | null {
  if (gaveUp) return t.SIGNAL_WARNING.gaveUp
  if (quality === 'flat') return t.SIGNAL_WARNING.flat
  if (quality === 'rail') return t.SIGNAL_WARNING.rail
  if (quality === 'recovering') return t.SIGNAL_WARNING.recovering(title)
  if (quality !== 'poor' && quality !== 'bad') return null
  return t.SIGNAL_WARNING.badLink(title, typeof delivery === 'number' ? Math.round(delivery * 100) : null)
}

/** Название потока сигнала в замечаниях. */
export function streamTitle(signal: string): string {
  return signal === 'eeg' ? 'ЭЭГ' : 'ЭМГ'
}

/** Текст состояния датчика роли: цвет только дополняет слова. */
export function linkStatus(d: SensorEntry): { text: string; tone: 'good' | 'warn' | 'bad' | 'muted' } {
  const l = t.SETUP.sensorsLink
  if (d.link === 'failed') return { text: l.failed, tone: 'bad' }
  if (d.link === 'lost' || !d.in_range) return { text: l.lost, tone: 'warn' }
  if (d.link === 'connecting') return { text: l.connecting, tone: 'muted' }
  if (d.link === 'connected') {
    if (d.contact === false) return { text: l.contactLost, tone: 'warn' }
    if (d.signal) return { text: l.signal, tone: 'good' }
    return { text: l.connected, tone: 'muted' }
  }
  return { text: l.idle, tone: 'muted' }
}
