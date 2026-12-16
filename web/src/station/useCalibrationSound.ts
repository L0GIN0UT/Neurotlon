import { useEffect, useRef } from 'react'
import { cuePlayer, cuesFor, DEFAULT_SOUND } from './sound.ts'
import type { Beat, CuePlayer, SoundSettings } from './sound.ts'
import type { CalibrationStepView } from './types.ts'

/** Что планировщику видно в шаге ЭЭГ: те же правила, что у `eegScene` на экране. */
export function beatOf(step: CalibrationStepView): Beat {
  const phase = step.phase === 'open' || step.phase === 'closed' ? step.phase : null
  const left = step.prep_left_s
  return {
    running: step.status === 'running',
    done: step.status === 'done',
    segment: step.segment ?? null,
    phase,
    prepLeft: typeof left === 'number' ? Math.max(1, Math.ceil(left)) : null,
  }
}

/**
 * Звук смены блока: играет на каждое новое сообщение моста о шаге, а не по таймеру окна.
 * `step` — шаг ЭЭГ (или `undefined`, если его нет в этой калибровке).
 */
export function useCalibrationSound(
  step: CalibrationStepView | undefined,
  settings: SoundSettings = DEFAULT_SOUND,
  player: CuePlayer = cuePlayer,
): void {
  const prev = useRef<Beat | null>(null)
  const beat = step ? beatOf(step) : null
  const latest = useRef({ settings, player, beat })
  useEffect(() => {
    latest.current = { settings, player, beat }
  })
  const present = beat !== null
  // заранее открыть звуковой контекст: первый сигнал не ждёт его запуска
  useEffect(() => {
    if (present && settings.enabled) latest.current.player.prime()
  }, [present, settings.enabled])
  const key = beat ? `${beat.running}|${beat.done}|${beat.segment}|${beat.phase}|${beat.prepLeft}` : ''
  useEffect(() => {
    const { settings: now, player: out, beat: next } = latest.current
    if (!next) {
      prev.current = null
      return
    }
    const cues = now.enabled ? cuesFor(prev.current, next, now.ticks) : []
    prev.current = next
    for (const cue of cues) out.play(cue, now.volume)
  }, [key])
}
