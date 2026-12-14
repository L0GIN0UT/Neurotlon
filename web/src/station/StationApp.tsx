import { AnimatePresence } from 'motion/react'
import { useEffect, useMemo, useState } from 'react'
import { readBridgeConfig } from './bridge.ts'
import type { BridgeConfig } from './bridge.ts'
import { CalibrationScreen } from './CalibrationScreen.tsx'
import { ConfirmScreen } from './ConfirmScreen.tsx'
import { Backdrop, BottomBar, TopBar } from './Frame.tsx'
import { commandForKey, screenKey } from './flow.ts'
import { accentFor, accentStyle, RESULT_STEP, stepOf } from './model.ts'
import { ScanScreen } from './ScanScreen.tsx'
import { Screen } from './Screen.tsx'
import { SetupScreen } from './SetupScreen.tsx'
import type { Direction } from './Screen.tsx'
import {
  BlockedScreen,
  BusyScreen,
  DoneScreen,
  PlayingScreen,
  ProblemScreen,
  RejectedScreen,
  ServerWarnings,
} from './StatusScreens.tsx'
import * as t from './texts.ts'
import type { Command, Snapshot } from './types.ts'
import { useStation } from './useStation.ts'
import './station.css'

function Body({
  snapshot,
  config,
  send,
  commandError,
  warnings,
}: {
  warnings: string[]
  snapshot: Snapshot
  config: BridgeConfig
  send: (command: Command) => void
  commandError: string | null
}) {
  const { state, discipline, players_needed: playersNeeded } = snapshot
  switch (state.kind) {
    case 'idle':
      return (
        <ScanScreen
          input={state.input}
          notice={state.notice}
          taken={state.taken}
          playersNeeded={playersNeeded}
          camera={snapshot.camera ?? null}
          send={send}
        />
      )
    case 'checking':
      return <BusyScreen title={t.CHECKING} players={state.taken} send={send} />
    case 'confirm':
      return (
        <ConfirmScreen
          config={config}
          candidate={state.candidate}
          taken={state.taken}
          notice={state.notice}
          isLast={state.is_last}
          discipline={discipline}
          playersNeeded={playersNeeded}
          send={send}
        />
      )
    case 'starting':
      return <BusyScreen title={t.STARTING} hint={t.STARTING_HINT} players={state.players} send={send} />
    case 'calibrating':
      return (
        <CalibrationScreen
          neuroplay={snapshot.neuroplay ?? null}
          notice={warnings.length > 0 ? <ServerWarnings warnings={warnings} send={send} /> : null}
          state={state}
          discipline={discipline}
          config={config}
          send={send}
        />
      )
    case 'playing':
      return (
        <PlayingScreen
          players={state.players}
          discipline={discipline}
          offline={state.offline}
          send={send}
        />
      )
    case 'done':
      return (
        <DoneScreen
          lines={state.lines}
          details={state.details}
          secondsLeft={state.seconds_left}
          secondsTotal={state.seconds_total}
        />
      )
    case 'problem':
      return <ProblemScreen reason={state.reason} send={send} />
    case 'blocked':
      return <BlockedScreen message={state.message} />
    case 'rejected':
      return <RejectedScreen items={state.items} exportedTo={state.exported_to} send={send} />
    case 'setup':
      return <SetupScreen state={state} send={send} commandError={commandError} />
  }
}

function Connected({ config }: { config: BridgeConfig }) {
  const { snapshot, connection, send, commandError } = useStation(config)
  const kind = snapshot?.state.kind

  useEffect(() => {
    if (!snapshot) return
    const onKey = (event: KeyboardEvent) => {
      if (event.ctrlKey || event.altKey || event.metaKey) return
      // Enter на сфокусированной второстепенной кнопке нажимает её, а не главное действие экрана.
      if (
        event.key === 'Enter' &&
        event.target instanceof HTMLButtonElement &&
        event.target.dataset.primary === undefined
      ) {
        return
      }
      const command = commandForKey(snapshot.state, event.key)
      if (command) {
        event.preventDefault()
        send(command)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [snapshot, send])

  // Вперёд по шагам экран уезжает влево, назад («Это не я») — вправо; после «Готово» снова вперёд.
  const step = kind ? stepOf(kind) : null
  const [nav, setNav] = useState<{ step: number | null; direction: Direction }>({
    step: null,
    direction: 1,
  })
  if (step !== null && step !== nav.step) {
    const back = nav.step !== null && nav.step !== RESULT_STEP && step < nav.step
    setNav({ step, direction: back ? -1 : 1 })
  }
  const direction = nav.direction

  const accent = accentFor(snapshot?.discipline ?? '')
  return (
    <div className="station" style={accentStyle(accent)}>
      <Backdrop discipline={snapshot?.discipline ?? ''} />
      <TopBar snapshot={snapshot} connection={connection} />
      {/* замечания стоят в потоке над экраном: кнопки под ними не прячутся */}
      <div className="stage-column">
        {snapshot && snapshot.state.kind !== 'setup' && snapshot.state.kind !== 'calibrating' && (
          <ServerWarnings warnings={snapshot.status.warnings ?? []} send={send} />
        )}
        <main className="stage">
          <AnimatePresence custom={direction}>
            {snapshot && (
              <Screen key={screenKey(snapshot.state)} direction={direction}>
                <Body
                  snapshot={snapshot}
                  config={config}
                  send={send}
                  commandError={commandError}
                  warnings={snapshot.status.warnings ?? []}
                />
              </Screen>
            )}
          </AnimatePresence>
        </main>
      </div>
      <BottomBar snapshot={snapshot} onShowRejected={() => send({ action: 'show_rejected' })} />
    </div>
  )
}

/** Интерфейс стенда: рисует состояние лаунчера, команды отправляет ему же. */
export function StationApp() {
  const config = useMemo(() => readBridgeConfig(window), [])
  if (!config) {
    return (
      <div className="station" style={accentStyle(accentFor(''))}>
        <main className="stage">
          <section className="screen center">
            <h1 className="big">{t.BRIDGE_LOST}</h1>
            <p className="lead">Окно открыто без лаунчера: запустите стенд через Electron.</p>
          </section>
        </main>
      </div>
    )
  }
  return <Connected config={config} />
}
