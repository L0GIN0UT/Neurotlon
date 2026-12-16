// Снимок состояния станции от лаунчера (launcher/src/neurotlon_launcher/snapshot.py).

export interface TeamView {
  number: number
  name: string
  color: string
}

export interface CandidateView {
  code: string
  display_name: string | null
  team: TeamView | null
  issues: string[]
  offline: boolean
  warned: boolean
  /** Относительная ссылка на фото в ядре (`/api/photo/NT03?v=…`), без токена; нет фото: `null`. */
  photo_url?: string | null
}

export interface RejectedItem {
  session_id: string
  codes: string[]
  error: string
}

export interface SetupFormView {
  server_url: string
  game_path: string
  ca_file: string
  camera: string
  sensors: string
  /** Старые ядра ещё присылают; веб его не читает и не отправляет. */
  devices?: Record<string, string>
  /** Дартс: сколько секунд круг прицела держит размер после открытия глаз. */
  circle_hold_s: number
  /** Дартс: за сколько секунд круг расходится. */
  circle_expand_s: number
  /** Дартс: путь к NeuroPlayPro.exe. */
  neuroplay_path: string
  /** Футбол: запасной режим с одним датчиком; назначается только здесь, на стенде. */
  single_sensor: boolean
  /** Отладка: мост пишет сигналы датчиков на диск; по умолчанию выключено. */
  record_signals: boolean
  /** Дартс и футбол: порог долёта, доля личного максимума 0.35…0.9. */
  reach_force: number
  /** Звук калибровки ЭЭГ; у старого ядра нет (тогда включён, 60 %, без тиков). */
  calibration_sound?: boolean
  /** Громкость звука, процентов 0…100. */
  sound_volume?: number
  /** Тики 3-2-1 на отсчёте перед блоком. */
  sound_ticks?: boolean
}

export type ElectrodeName = 'Fp1' | 'Fp2' | 'T3' | 'T4' | 'O1' | 'O2'
export type ElectrodeQuality = 'good' | 'unstable' | 'bad' | 'none'

/** Посадка одного электрода повязки (оценивает мост); `reason` у `unstable` и `bad`. */
export interface ElectrodeView {
  name: ElectrodeName
  quality: ElectrodeQuality
  reason?: 'flat' | 'mains' | 'noise'
}

export type SensorLinkState = 'connecting' | 'connected' | 'failed' | 'lost'

/** Устройство из фонового поиска ядра. Назначенные идут первыми, остальные по времени обнаружения. */
export interface SensorEntry {
  id: string
  name: string
  kind: 'lsl' | 'callibri'
  /** Только поток LSL: компьютер, число каналов и частота. */
  host?: string
  channels?: number
  rate_hz?: number
  serial: string | null
  address: string
  rssi: number | null
  in_range: boolean
  age_s: number
  role: string | null
  link: SensorLinkState | null
  battery: number | null
  contact: boolean | null
  signal: boolean | null
  level: number | null
  /** Причина сбоя по-русски (при `link === 'failed'`). */
  error: string | null
  /** Замечание к потоку ЭМГ: `poor`, `bad` или `flat`; без замечаний поля нет. */
  quality?: string | null
  /** Доля дошедших пакетов 0…1. */
  delivery?: number | null
  /** Только подключённый BrainBit; у старого ядра поля нет. */
  electrodes?: ElectrodeView[] | null
}

export interface SensorsView {
  phase: 'idle' | 'scanning' | 'stopped' | 'error'
  error: string | null
  /** Что ядро сделало само, например перезапустило зависший поиск. */
  note?: string
  devices: SensorEntry[]
}

/** Старый результат блокирующего поиска; уйдёт вместе с `sensors_scan` в PR-уборке ядра. */
export interface SensorDevice {
  kind: string
  name: string
  serial: string
  address: string
}

export type SetupFields = Omit<SetupFormView, 'devices'> & {
  token: string
}

/** `skipped`: задачу ЭЭГ пропустили с разрешения волонтёра. */
export type CalibrationStatus = 'pending' | 'running' | 'done' | 'failed' | 'skipped'
/** `tense`/`relax` у идущего шага ЭМГ; `countdown`/`waiting` ядро ставит до старта: читать только при `running`. */
export type CalibrationPhase = 'tense' | 'relax' | 'open' | 'closed' | 'countdown' | 'waiting' | 'intro'

export interface SensorView {
  signal: string
  /** Готовое название («ЭМГ», «ЭЭГ», «ЭМГ игрока 1 (слева)»); у старого ядра нет. */
  title?: string
  /** Подключение: `connected` | `connecting` | `missing` («не найден»); у старого ядра нет. */
  status?: string
  state: string
  battery: number | null
  /** Замечание к потоку ЭМГ: `poor`, `bad` или `flat`; без замечаний поля нет. */
  quality?: string | null
  /** Доля дошедших пакетов 0…1. */
  delivery?: number | null
  /** Мост не восстановил связь сам: нужно выключить и включить датчик. */
  gave_up?: boolean
}

export interface CalibrationPartView {
  signal: string
  status: CalibrationStatus
  progress: number
  reason_text: string | null
}

export type CalibrationStage = 'connecting' | 'intro' | 'countdown' | 'running' | 'review'

export interface CalibrationStepView {
  /** `emg` | `eeg`; старое ядро присылает `muscle` | `brain` (понимаются как алиасы). */
  id: string
  /** Готовое название («Калибровка ЭМГ»); у старого ядра нет, тогда подставляется по сигналу. */
  title?: string
  /** `waiting` | `countdown` | `running` | `done` | `failed`; у старого ядра нет. */
  stage?: string
  /** Целая секунда отсчёта 5…1 перед стартом шага. */
  countdown_s?: number | null
  step: 'cycle' | 'blocks'
  /** ЭЭГ: сколько секунд отсчёта моста перед блоком; вне отсчёта null. */
  prep_left_s?: number | null
  signals: string[]
  status: CalibrationStatus
  progress: number
  segment: number | null
  segments_total: number
  phase: CalibrationPhase | null
  phase_left_s: number | null
  reason_text: string | null
  /** Статус и причина по каждому сигналу шага (в понге по игроку). */
  parts?: CalibrationPartView[]
}

export type StateView =
  | { kind: 'idle'; input: string; notice: string | null; taken: CandidateView[] }
  | { kind: 'checking'; code: string; taken: CandidateView[] }
  | {
      kind: 'confirm'
      candidate: CandidateView
      taken: CandidateView[]
      notice: string | null
      is_last: boolean
    }
  | { kind: 'starting'; players: CandidateView[] }
  | {
      kind: 'calibrating'
      players: CandidateView[]
      link: 'connecting' | 'live' | 'lost'
      sensors: SensorView[]
      /** Посадка электродов ЭЭГ вживую; null или нет поля: мост не оценивает. */
      electrodes?: ElectrodeView[] | null
      /** Настройка стенда: порог долёта; у старого ядра нет. */
      reach_force?: number
      /** Звук калибровки ЭЭГ; у старого ядра нет. */
      sound?: { enabled: boolean; volume: number; ticks: boolean }
      steps: CalibrationStepView[]
      current: string | number | null
      ready: boolean
      /** Круги калибровки ЭЭГ кончились без подтверждения: можно разрешить игру по запасной шкале. */
      can_simplify?: boolean
      /** Общая стадия; у старого ядра нет: тогда по `ready` и шагам. */
      stage?: CalibrationStage
      /** Запасной вариант: сейчас отсчёт лежит в `steps[].countdown_s` текущего шага. */
      countdown_s?: number | null
      /** Текст ошибки подключения (через 30 с на `connecting`); null — ошибки нет. */
      connect_error?: string | null
    }
  | { kind: 'playing'; players: CandidateView[]; offline: boolean }
  | {
      kind: 'done'
      lines: string[]
      /** Подробности под строкой с тем же номером: змейка и ворота, счёт по сетам. */
      details?: (string | null)[]
      seconds_left: number
      seconds_total: number
    }
  | { kind: 'problem'; reason: string; players: CandidateView[] }
  | { kind: 'blocked'; message: string }
  | { kind: 'rejected'; items: RejectedItem[]; exported_to: string | null }
  | {
      kind: 'setup'
      phase: 'form' | 'checking' | 'ok' | 'saved'
      error: string | null
      discipline: string | null
      players_needed: number | null
      form: SetupFormView
      has_token: boolean
      games_bundled: boolean
      game: string
      /** Папка отладочных записей сигналов; у старого ядра поля нет. */
      recordings_dir?: string
      sensors_available: boolean
      roles: string[]
      /** Роли определены (токен проверен); у старого ядра поля нет, тогда по непустому `roles`. */
      roles_known?: boolean
      /** Подсказка, если от прежней настройки остались роли, которых больше нет. */
      roles_hint?: string | null
      /** Живой поиск датчиков; у старого ядра поля нет. */
      sensors?: SensorsView
      /** NeuroPlayPro на стенде дартса; `null`: программа не нужна. */
      neuroplay?: NeuroPlayView | null
      scan: {
        seconds: number
        phase: 'idle' | 'scanning' | 'done'
        devices: SensorDevice[]
        error: string | null
      }
    }

export interface StatusView {
  pending: number
  rejected: number
  online: boolean | null
  /** Замечания сервера к принятым результатам, пока волонтёр не нажал «Понятно». */
  warnings?: string[]
}

export interface NeuroPlayView {
  phase: string
  can_open: boolean
  /** Выключить фильтрацию данных в LSL лаунчеру не удалось. */
  filtered?: boolean
}

export interface Snapshot {
  /** Рабочий режим стенда дартса; `null`: программа повязки не нужна. */
  neuroplay?: NeuroPlayView | null
  camera?: string | null
  sensors?: { mode: string; ok: boolean; error: string | null } | null
  discipline: string
  players_needed: number
  status: StatusView
  state: StateView
}

export type Command =
  | { action: 'neuroplay_open' }
  | { action: 'type_char' | 'enter_code' | 'calibration_retry'; value: string }
  | { action: 'setup_check' | 'setup_save' | 'setup_form'; value: SetupFields }
  | { action: 'sensors_scan_start' | 'sensors_scan_stop'; value?: undefined }
  | { action: 'calibration_begin'; value?: undefined }
  | { action: 'sensors_assign'; value: { role: string; id: string } }
  | { action: 'sensors_unassign'; value: { role: string } }
  | {
      action:
        | 'backspace'
        | 'submit_input'
        | 'confirm'
        | 'cancel'
        | 'retry'
        | 'back'
        | 'calibration_continue'
        | 'calibration_restart'
        | 'calibration_simplified'
        | 'dismiss_warnings'
        | 'show_rejected'
        | 'close_rejected'
        | 'export_rejected'
    }
