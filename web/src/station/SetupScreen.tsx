import { motion } from 'motion/react'
import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { cameraConstraints, listCameras } from './camera.ts'
import type { CameraInfo } from './camera.ts'
import { Icon } from './Icon.tsx'
import { BreakablePath, Notice } from './Notice.tsx'
import { ScrollColumn } from './ScrollColumn.tsx'
import { Select } from './Select.tsx'
import { SensorsSection } from './SensorsSection.tsx'
import { ReachOption, RecordOption, StationOptions } from './StationOptions.tsx'
import * as t from './texts.ts'
import type { Command, SetupFields, StateView } from './types.ts'

type SetupState = Extract<StateView, { kind: 'setup' }>

declare global {
  interface Window {
    /** Диалоги выбора файла: даёт окно Electron (preload). */
    stationShell?: {
      pickFile: (kind: 'game' | 'cert') => Promise<string | null>
      /** Уступить экран другой программе (NeuroPlayPro). */
      stepAside?: () => Promise<void>
    }
  }
}

interface FieldProps {
  label: string
  hint?: string
  value: string
  placeholder: string
  onChange: (value: string) => void
  type?: 'text' | 'password'
  action?: { label: string; onClick: () => void } | undefined
  autoFocus?: boolean
}

function Field({ label, hint, value, placeholder, onChange, type = 'text', action, autoFocus }: FieldProps) {
  return (
    <label className="setup-field">
      <span className="setup-label">{label}</span>
      <span className="setup-input">
        <input
          type={type}
          value={value}
          placeholder={placeholder}
          autoFocus={autoFocus}
          spellCheck={false}
          autoComplete="off"
          onChange={(event) => onChange(event.target.value)}
        />
        {action && (
          <button type="button" className="setup-action" onClick={action.onClick}>
            {action.label}
          </button>
        )}
      </span>
      {hint && <span className="setup-hint">{hint}</span>}
    </label>
  )
}

/** Выбор камеры для QR: список подключённых и живое превью выбранной. */
function CameraPicker({ value, onChange }: { value: string; onChange: (label: string) => void }) {
  const [cameras, setCameras] = useState<CameraInfo[] | null>(null)
  const video = useRef<HTMLVideoElement>(null)

  useEffect(() => {
    let alive = true
    const refresh = () => void listCameras().then((list) => alive && setCameras(list))
    refresh()
    navigator.mediaDevices?.addEventListener?.('devicechange', refresh)
    return () => {
      alive = false
      navigator.mediaDevices?.removeEventListener?.('devicechange', refresh)
    }
  }, [])

  useEffect(() => {
    let stream: MediaStream | null = null
    let alive = true
    const element = video.current
    if (typeof navigator.mediaDevices?.getUserMedia !== 'function' || !element) return
    cameraConstraints(value || null)
      .then((constraints) => navigator.mediaDevices.getUserMedia(constraints))
      .then((media) => {
        if (!alive) return media.getTracks().forEach((track) => track.stop())
        stream = media
        element.srcObject = media
        void element.play()
      })
      .catch(() => undefined)
    return () => {
      alive = false
      stream?.getTracks().forEach((track) => track.stop())
    }
  }, [value])

  const none = cameras !== null && cameras.length === 0
  const missing = value !== '' && cameras !== null && !cameras.some((c) => c.label === value)
  const options = [
    { value: '', label: none ? t.SETUP.cameraNone : t.SETUP.cameraDefault },
    ...(cameras ?? []).map((camera) => ({ value: camera.label, label: camera.label })),
  ]
  return (
    <div className="setup-field">
      <span className="setup-label" id="setup-camera-label">
        {t.SETUP.camera}
      </span>
      <div className="setup-camera">
        <video ref={video} muted playsInline className="setup-preview" />
        <div className="setup-camera-side">
          <Select
            labelId="setup-camera-label"
            value={missing ? '' : value}
            options={options}
            onChange={onChange}
            disabled={none}
          />
          {missing && <span className="setup-hint warn">{t.SETUP.cameraMissing}</span>}
        </div>
      </div>
    </div>
  )
}

/** Настройки сохранены: ядро отпускает датчики и перезапускается. Заменяет кнопки формы. */
function LaunchStatus() {
  return (
    <div className="setup-launch" role="status" data-testid="setup-launch">
      <span className="scan-spinner" aria-hidden />
      <ul>
        <li className="done">
          <Icon name="check" />
          {t.SETUP.launchSaved}
        </li>
        <li>{t.SETUP.launchRelease}</li>
        <li>{t.SETUP.launchStart}</li>
      </ul>
    </div>
  )
}

/** Первая настройка: адрес сервера, токен станции, игра. Дисциплину сообщает сервер. */
export function SetupScreen({
  state,
  send,
  commandError = null,
}: {
  state: SetupState
  send: (command: Command) => void
  /** Текст отказа ядра на последнюю команду (например, «подключить» до ввода токена). */
  commandError?: string | null
}) {
  const [fields, setFields] = useState<SetupFields>(() => {
    const { devices: _legacy, ...form } = state.form
    return { ...form, token: '' }
  })
  const [showToken, setShowToken] = useState(false)
  // Сохранить можно только проверенное: правка поля после проверки сбрасывает «готово».
  const [checked, setChecked] = useState<SetupFields | null>(null)
  const saved = state.phase === 'saved'
  const busy = state.phase === 'checking' || saved
  const ready = state.phase === 'ok' && checked !== null && same(checked, fields)
  // Токен, адрес или сертификат изменились: ядро само (с задержкой) проверит токен и узнает роли.
  // «Один датчик» меняет роли датчиков: ядру нужна свежая форма и в этом случае.
  const formKey = [
    fields.server_url,
    fields.token,
    fields.ca_file,
    fields.single_sensor,
    // от них зависит, нужна ли программа повязки и где она
    fields.sensors,
    fields.neuroplay_path,
  ].join('\n')
  const lastForm = useRef(formKey)
  const latest = useRef({ fields, send })
  useEffect(() => {
    latest.current = { fields, send }
  })
  useEffect(() => {
    if (lastForm.current === formKey) return
    lastForm.current = formKey
    latest.current.send({ action: 'setup_form', value: latest.current.fields })
  }, [formKey])
  const set = (key: keyof SetupFields) => (value: string) => setFields((f) => ({ ...f, [key]: value }))

  const pick = (kind: 'game' | 'cert', key: 'game_path' | 'ca_file') => {
    const shell = window.stationShell
    return shell
      ? { label: t.SETUP.browse, onClick: () => void shell.pickFile(kind).then((path) => path && set(key)(path)) }
      : undefined
  }

  const check = (event?: FormEvent) => {
    event?.preventDefault()
    if (busy) return
    setChecked(fields)
    send({ action: 'setup_check', value: fields })
  }

  return (
    <form className="setup" onSubmit={check} data-phase={state.phase}>
      <div className={`setup-card card${state.sensors_available ? '' : ' setup-card-one'}`}>
        <header className="setup-head">
          <h1 className="setup-title">{t.SETUP.title}</h1>
          <p className="setup-lead">{t.SETUP.lead}</p>
        </header>

        <div className="setup-columns">
          <fieldset className="setup-fields" disabled={saved}>
            <ScrollColumn>
              <Field
                label={t.SETUP.server}
                value={fields.server_url}
                placeholder={t.SETUP.serverHint}
                onChange={set('server_url')}
                autoFocus
              />
              <Field
                label={t.SETUP.token}
                hint={state.has_token ? t.SETUP.tokenSaved : t.SETUP.tokenHint}
                value={fields.token}
                placeholder={state.has_token ? '••••••••••••' : ''}
                type={showToken ? 'text' : 'password'}
                onChange={set('token')}
                action={{ label: showToken ? t.SETUP.hide : t.SETUP.show, onClick: () => setShowToken((v) => !v) }}
              />
              <Field
                label={t.SETUP.game}
                hint={state.games_bundled ? t.SETUP.gameAutoHint : undefined}
                value={fields.game_path}
                placeholder={state.games_bundled ? t.SETUP.gameAuto : t.SETUP.gameHint}
                onChange={set('game_path')}
                action={pick('game', 'game_path')}
              />
              {ready && state.game && (
                <span className="setup-hint">
                  {t.SETUP.gameWillRun}: <BreakablePath path={state.game} />
                </span>
              )}
              <Field
                label={t.SETUP.cert}
                hint={t.SETUP.certHint}
                value={fields.ca_file}
                placeholder=""
                onChange={set('ca_file')}
                action={pick('cert', 'ca_file')}
              />
              <CameraPicker value={fields.camera} onChange={set('camera')} />
              <StationOptions state={state} fields={fields} setFields={setFields} />
              <ReachOption state={state} fields={fields} setFields={setFields} />
            </ScrollColumn>
            {state.sensors_available && (
              <ScrollColumn>
                <SensorsSection
                  state={state}
                  fields={fields}
                  setFields={setFields}
                  send={send}
                  notice={saved ? null : commandError}
                  frozen={saved}
                />
                <RecordOption state={state} fields={fields} setFields={setFields} />
              </ScrollColumn>
            )}
          </fieldset>
        </div>

        {/* итог проверки и кнопки вне прокрутки: всегда на виду и на одном месте */}
        <div className="setup-bottom">
          <div className="setup-result" aria-live="polite">
            {state.phase === 'checking' && (
              <div className="notice notice-info">
                <span className="scan-spinner" aria-hidden />
                <div className="notice-text">{t.SETUP.checking}</div>
              </div>
            )}
            {state.error && (
              <motion.div key={state.error} initial={{ opacity: 0, y: -6 }} animate={{ opacity: 1, y: 0 }}>
                <Notice tone="bad">{state.error}</Notice>
              </motion.div>
            )}
            {ready && state.discipline && (
              <motion.div initial={{ opacity: 0, scale: 0.98 }} animate={{ opacity: 1, scale: 1 }}>
                <Notice tone="good" testId="setup-ok">
                  <b>
                    {t.SETUP.connected} «{t.DISCIPLINE_NAMES[state.discipline] ?? state.discipline}»
                  </b>
                  {' · '}
                  {state.players_needed === 2 ? t.SETUP.playersTwo : t.SETUP.playersOne}
                  {state.game && (
                    <div className="notice-sub setup-game" data-testid="setup-game" title={state.game}>
                      {t.SETUP.gameWillRun}: {fileName(state.game)}
                    </div>
                  )}
                </Notice>
              </motion.div>
            )}
          </div>

          <div className="setup-footer" data-saved={saved || undefined}>
            <div className="setup-actions" aria-hidden={saved || undefined}>
              <button type="submit" className="ghost wide setup-check" disabled={busy}>
                {t.SETUP.check}
              </button>
              <button
                type="button"
                className="play setup-save"
                disabled={!ready || busy}
                onClick={() => send({ action: 'setup_save', value: fields })}
              >
                <Icon name="play" />
                {t.SETUP.save}
              </button>
            </div>
            {saved && <LaunchStatus />}
          </div>
        </div>
      </div>
    </form>
  )
}

const fileName = (path: string): string => path.split(/[/\\]/).pop() ?? path

function same(a: SetupFields, b: SetupFields): boolean {
  return (
    a.server_url === b.server_url &&
    a.token === b.token &&
    a.game_path === b.game_path &&
    a.ca_file === b.ca_file &&
    a.camera === b.camera &&
    a.circle_hold_s === b.circle_hold_s &&
    a.circle_expand_s === b.circle_expand_s &&
    a.neuroplay_path === b.neuroplay_path &&
    a.sensors === b.sensors &&
    a.single_sensor === b.single_sensor &&
    a.record_signals === b.record_signals &&
    a.reach_force === b.reach_force
  )
}
