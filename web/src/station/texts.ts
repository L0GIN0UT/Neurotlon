// Тексты интерфейса станции. Тексты ошибок машины (неверный ID и т. п.) приходят уже по-русски.

export const BRAND = 'Нейротлон'
export const BRAND_SUB = 'BCI Samara-2027'

export const DISCIPLINE_NAMES: Record<string, string> = {
  darts: 'Дартс',
  football: 'Футбол',
  pong: 'Понг',
}

export const STEPS = ['Бейдж', 'Проверка', 'Калибровка', 'Игра', 'Результат'] as const

export const LINK = { live: 'Связь есть', lost: 'Нет связи', unknown: 'Проверяем связь' }
export const BRIDGE_LOST = 'Нет связи с лаунчером'
export const SENSORS_DOWN = 'Датчики не подключены'

export const SCAN_PROMPT = 'Покажите QR-код бейджа камере'
export const SCAN_PROMPT_PONG = ['Игрок 1: покажите QR-код бейджа', 'Игрок 2: покажите QR-код бейджа']
export const TYPE_HINT = 'или введите номер бейджа'
export const ID_PLACEHOLDER = 'NT07'
export const NEXT = 'Далее'
export const SLOT = ['Игрок 1', 'Игрок 2']
export const SIDE = ['слева', 'справа']
export const SLOT_WAITING = 'ждём бейдж'
export const NO_CAMERA = 'Камера недоступна'
export const NO_CAMERA_HINT = 'Введите номер бейджа справа'
export const CAMERA_STARTING = 'Запускаем камеру…'

export const CHECKING = 'Проверяем участника…'
export const STARTING = 'Запускаем игру…'
export const STARTING_HINT = 'Подключаем датчики, это займёт несколько секунд'
export const PLAYING = 'Идёт игра'
export const PLAYING_HINT = 'Следуйте подсказкам на экране игры'
export const PLAYING_OFFLINE = 'Нет связи с сервером: результат отправится позже'
export const WARNINGS_TITLE = 'Замечание сервера'
export const WARNINGS_OK = 'Понятно'

export const PLAY = 'Играть'
export const PLAY_NEXT = 'Дальше'
export const NOT_ME = 'Это не я'
export const INFO = { participant: 'Участник', team: 'Команда', discipline: 'Дисциплина' }
export const TEAM_NONE = 'Команда ещё не назначена'
export const OFFLINE_WARNING = 'Нет связи с сервером: проверка не выполнена, результат отправится позже'
export const ISSUES: Record<string, string> = {
  not_checked_in: 'Нет отметки о регистрации',
  already_completed: 'Эту дисциплину уже проходил(а)',
  busy_on_other_station: 'Играет на другом стенде',
  no_pair_assigned: 'Не назначена пара',
  not_opponents: 'Не соперник по сетке',
}

export const photoAlt = (code: string): string => `Фото участника ${code}`

export const DONE = 'Готово!'
export const POINTS_UNIT = 'очк.'

export const PROBLEM = 'Техническая проблема'
export const PROBLEM_HINT = 'Позовите волонтёра. Можно повторить игру или вернуться назад.'
export const RETRY = 'Повторить'

export const BLOCKED = 'Стенд остановлен'
export const BLOCKED_CALL = 'Позовите организатора'
export const BLOCKED_HINT = 'Исправьте станцию в админке или откройте настройку стенда (Ctrl+Alt+S)'

export const REJECTED_TITLE = 'Отклонённые результаты'
export const REJECTED_HINT = 'Покажите волонтёру или нажмите F2'
export const REJECTED_EMPTY = 'Отклонённых результатов нет'
export const REJECTED_COLUMNS = ['Сессия', 'Участники', 'Причина']
export const EXPORT = 'Экспорт в файл'
export const BACK = 'Назад'
export const exportedTo = (path: string): string => `Сохранено: ${path}`

export const QUEUE = (n: number): string => `Ждут отправки: ${n}`
export const REJECTED_CHIP = (n: number): string => `Не принято сервером: ${n}`

export const teamLine = (number: number, name: string): string => `Команда ${number}: ${name}`

/** «NT03: 8 очк.» → подпись и значение; строка без «: » целиком идёт в подпись. */
export function splitResultLine(line: string): { label: string; value: string } {
  const at = line.indexOf(': ')
  return at < 0 ? { label: line, value: '' } : { label: line.slice(0, at), value: line.slice(at + 2) }
}

export const SETUP = {
  title: 'Настройка стенда',
  lead: 'Делается один раз. Дальше стенд запускается сам и работает без админа.',
  server: 'Адрес сервера',
  serverHint: 'https://192.168.1.10',
  token: 'Токен станции',
  tokenHint:
    'Его выдаёт админка при создании станции. По токену сервер узнаёт дисциплину стенда и принимает результаты именно от него.',
  tokenSaved: 'Сохранён. Оставьте пустым, чтобы не менять',
  show: 'Показать',
  hide: 'Скрыть',
  game: 'Игра (файл .exe)',
  gameHint: 'C:/Neurotlon/games/Darts/Darts.exe',
  gameAuto: 'Подбирается по станции',
  gameAutoHint: 'Игры входят в установщик: нужная выбирается по токену станции. Файл можно указать вручную.',
  gameWillRun: 'Будет запущена игра',
  cert: 'Сертификат зала',
  certHint: 'Необязательно. Корневой сертификат, если сервер с самоподписанным',
  browse: 'Выбрать…',
  sensors: 'Датчики',
  sensorsHardware: 'Настоящие датчики',
  sensorsEmulate: 'Эмуляция (без датчиков)',
  sensorsExternal: 'Мост запущен отдельно',
  sensorsModeHint: {
    hardware: 'Callibri по Bluetooth, ЭЭГ потоком LSL из NeuroPlayPro: включите Bluetooth и датчики.',
    emulate: 'Сигналы подаются сами, игра проходит всё по сценарию. Для проверки установки и игр без датчиков.',
    '': 'Для разработчика: мост датчиков запускается вручную.',
  } as Record<string, string>,
  sensorsFind: 'Искать датчики',
  sensorsSearching: 'Поиск…',
  sensorsFound: (n: number): string => `найдено ${n}`,
  sensorsStop: 'Остановить',
  sensorsStopped: 'Поиск остановлен',
  sensorsAgain: 'Искать снова',
  sensorsFailed: 'Поиск не работает',
  sensorsIdle: 'Поиск не запущен',
  sensorsSearchHint: 'Список обновляется сам. Поиск остановится через минуту без нажатий.',
  sensorsWaiting: 'Пока ничего не видно: включите датчик и поднесите его к ПК.',
  sensorsNone: 'Датчики не найдены',
  sensorsNoneTips: [
    'Датчик включён (светодиод мигает) и лежит рядом с ПК.',
    'Он не подключён в настройках Bluetooth Windows: удалите его оттуда, иначе он не виден для поиска.',
    'Bluetooth на этом ПК включён.',
    'Датчик заряжен; попробуйте выключить и включить его.',
  ],
  sensorsAssigned: 'Назначены',
  sensorsFoundTitle: 'Найденные устройства',
  sensorsRoleEmpty: 'Не выбран: нажмите «Подключить» у датчика ниже',
  sensorsDisconnect: 'Отключить',
  sensorsConnect: 'Подключить',
  sensorsReplace: 'Заменить',
  sensorsPickRole: 'Для какой роли',
  sensorsStream: (host: string, channels: number | undefined, rate: number | undefined): string =>
    [host, channels ? `каналов ${channels}` : '', rate ? `${Math.round(rate)} Гц` : ''].filter(Boolean).join(' · '),
  sensorsSerialAfter: 'номер после подключения',
  sensorsSerialLabel: 'Номер',
  sensorsBattery: (n: number): string => `Заряд ${n}%`,
  sensorsOffline: (s: number): string => `нет в эфире ${s} с`,
  sensorsNotNeeded: 'не нужен этой станции',
  sensorsLevelHint: 'Напрягите мышцу с датчиком: полоска должна расти.',
  sensorsLevelLabel: 'Уровень сигнала мышцы',
  sensorsRssi: (bars: number, dbm: number | null): string =>
    dbm === null ? 'Уровень приёма неизвестен' : `Уровень приёма ${bars} из 4 (${dbm} дБм)`,
  sensorsLink: {
    connecting: 'Подключение…',
    failed: 'Ошибка подключения',
    lost: 'Не в эфире',
    offline: 'Не в эфире',
    idle: 'Не подключён',
    connected: 'Подключён',
    contactLost: 'Нет контакта',
    signal: 'Сигнал есть',
  },
  neuroplayPath: 'Файл NeuroPlayPro.exe',
  circleHold: 'Круг держится после открытия глаз, с',
  circleHoldHint: 'Дартс: столько круг прицела остаётся узким, когда участник открыл глаза.',
  circleExpand: 'Круг расходится, с',
  circleExpandHint: 'Дартс: за это время круг прицела возвращается к исходному размеру.',
  recordSignals: 'Записывать сигналы (для отладки)',
  recordSignalsWarning: 'Файлы содержат биосигналы участников: после отладки удалите',
  recordSignalsFolder: 'Папка записей',
  reachForce: 'Порог долёта',
  reachForceHint:
    'С этой силы рывка (от личного максимума) дротик долетает, а мяч докатывается. Порог срабатывания рывка не меняется.',
  singleSensor: 'Один датчик (запасной режим)',
  singleSensorHint: 'Вместо датчиков «влево» и «вправо» один: расслабление и напряжение.',
  footballRoles: {
    emg_left: 'Датчик 1 (влево)',
    emg_right: 'Датчик 2 (вправо)',
  } as Record<string, string>,
  sensorsNeedCheck: 'Введите токен станции: станет понятно, какие датчики нужны.',
  sensorsDeviceKind: { lsl: 'Поток LSL', callibri: 'Callibri' } as Record<string, string>,
  roles: {
    eeg: 'ЭЭГ (поток LSL)',
    emg: 'ЭМГ (Callibri)',
    emg_left: 'Датчик игрока 1 (слева)',
    emg_right: 'Датчик игрока 2 (справа)',
  } as Record<string, string>,
  roleKind: { eeg: 'lsl', emg: 'callibri', emg_left: 'callibri', emg_right: 'callibri' } as Record<
    string,
    string
  >,
  camera: 'Камера для QR',
  cameraDefault: 'По умолчанию',
  cameraNone: 'Камеры не найдены',
  cameraMissing: 'Выбранной камеры сейчас нет, будет использована камера по умолчанию',
  check: 'Проверить подключение',
  checking: 'Проверяем…',
  save: 'Сохранить и запустить',
  launchSaved: 'Настройки сохранены',
  launchRelease: 'Отпускаем датчики',
  launchStart: 'Запускаем стенд…',
  connected: 'Подключена станция',
  playersOne: '1 игрок',
  playersTwo: '2 игрока: слева и справа',
}

/** Замечания к потоку ЭМГ: калибровка и настройка стенда. */
export const SIGNAL_WARNING = {
  badLink: (title: string, percent: number | null): string =>
    percent === null ? `Плохая связь с датчиком ${title}` : `Плохая связь с датчиком ${title}: доходит ${percent} %`,
  recovering: (title: string): string => `Восстанавливаем связь с датчиком ${title}…`,
  gaveUp: 'Связь с датчиком не восстановилась: выключите и включите датчик',
  flat: 'Сигнал ЭМГ плоский: датчик не передаёт сигнал. Проверьте, что электроды подключены к датчику и прилегают к коже',
  rail: 'Сигнал ЭМГ упирается в предел: электрод отходит или пересох. Прижмите датчик плотнее или замените электроды и подождите 10 секунд',
}

/** Посадка электродов повязки: схема головы и подсказки волонтёру. */
export const CONTACT = {
  title: 'Электроды повязки (вид сверху, нос вверху)',
  quality: { good: 'хорошо', unstable: 'неустойчиво', bad: 'плохо', none: 'нет данных' },
  /** Одна короткая строка: что поправить. */
  short: {
    places: {
      Fp1: 'спереди слева',
      Fp2: 'спереди справа',
      T3: 'слева у уха',
      T4: 'справа у уха',
      O1: 'сзади слева',
      O2: 'сзади справа',
    },
    fix: (places: string): string => `Поправьте: ${places}. Раздвиньте волосы и прижмите.`,
    allGood: 'Все электроды сидят хорошо',
    allBad: 'Поправьте все: наденьте повязку плотнее.',
    noData: 'Нет данных: подождите несколько секунд.',
  },
  warning: 'Сзади (O1, O2) плохой контакт: калибровка может не получиться. Лучше сначала поправить.',
}

export const CALIB = {
  title: 'Калибровка датчиков',
  steps: 'Шаги калибровки',
  link: { connecting: 'Подключаем мост датчиков…', lost: 'Мост датчиков не отвечает' },
  linkLostHint: 'Проверьте, что датчики включены, и повторите. Если не помогает, позовите волонтёра.',
  getReady: 'Приготовьтесь',
  tense: 'НАПРЯГИТЕ',
  relax: 'РАССЛАБЬТЕ',
  tenseHint: 'Напрягите мышцу с датчиком',
  relaxHint: 'Расслабьте мышцу с датчиком',
  readyHint: 'Ждём сигнал от датчика',
  eeg: {
    introTitle: 'Объясните участнику',
    intro: [
      'Участник сидит спокойно, лицо расслаблено.',
      'Вы четыре раза по 15 секунд говорите: «Откройте глаза» и «Закройте глаза». Звуков не будет.',
      'С открытыми глазами участник смотрит на точку.',
    ],
    begin: 'Начать',
    say: { open: 'Скажите: откройте глаза', closed: 'Скажите: закройте глаза' },
    now: { open: 'Глаза открыты', closed: 'Глаза закрыты' },
    hint: { open: 'Участник смотрит на точку', closed: 'Участник сидит с закрытыми глазами' },
    next: { open: 'Дальше скажете: «Откройте глаза»', closed: 'Дальше скажете: «Закройте глаза»' },
    last: 'Это последний блок',
    startsIn: (n: number): string => `Запись начнётся через ${n}`,
    finished: 'Сначала скажите участнику: откройте глаза',
  },
  stepNumber: (n: number, total: number, what: string): string => `Шаг ${n} из ${total} · ${what}`,
  blockNumber: (n: number, total: number): string => `Блок ${n} из ${total}`,
  cycleLead: 'Расслабляйте и напрягайте мышцу с датчиком по подсказкам',
  secondsShort: 'с',
  timeLeft: 'До смены',
  statusPending: 'Ожидает',
  statusRunning: 'Идёт',
  statusDone: 'Готово',
  statusFailed: 'Не удалось',
  statusSkipped: 'Пропущен',
  simplify: 'Играть по упрощённой шкале',
  simplifyTitle: 'Играть по упрощённой шкале?',
  simplifyLead:
    'Сигнал будет считаться только по открытым глазам. Игра и очки как обычно. У следующего участника калибровка снова полная.',
  simplifyConfirm: 'Да, разрешить',
  simplifyCancel: 'Отмена',
  failedDefault: 'Шаг не пройден',
  failedTitle: 'Калибровка не удалась',
  retry: 'Повторить',
  restart: 'Начать заново',
  stepNames: {
    emg: 'Калибровка ЭМГ',
    eeg: 'Калибровка ЭЭГ',
    emg_left: 'Калибровка ЭМГ: игрок 1',
    emg_right: 'Калибровка ЭМГ: игрок 2',
  } as Record<string, string>,
  stepBoth: 'Калибровка ЭМГ',
  connectingTitle: 'Подключаем датчики…',
  connectingLead: 'Калибровка начнётся, когда все датчики будут подключены.',
  titleHead: 'Калибровка',
  countdownCalibration: (what: string): string => `скоро начнётся калибровка ${what}`,
  countdownLead: (what: string): string => `Приготовьтесь: ${what}`,
  countdownLabel: 'Секунд до начала',
  stepSubtitles: {
    cycle: '20 секунд: расслабление и напряжение',
    blocks: 'глаза открыты и закрыты, около минуты',
  },
  trackNames: {
    eeg: 'ЭЭГ',
    emg: 'ЭМГ',
    emg_left: 'Игрок 1 (слева)',
    emg_right: 'Игрок 2 (справа)',
  } as Record<string, string>,
  footballTrackNames: {
    emg_left: 'Датчик 1 (влево)',
    emg_right: 'Датчик 2 (вправо)',
  } as Record<string, string>,
  player: (n: number): string => `Игрок ${n}`,
  playerSide: ['слева', 'справа'],
  checkTitle: 'Проверка сигнала',
  checkLead: 'Последние 10 секунд. Серым отмечены участки, где сигнал недействителен.',
  tipEmg: 'Резко напрягите мышцу с датчиком: должна появиться отметка',
  tipFootball: 'Резко напрягите мышцу с датчиком 1, потом с датчиком 2: отметка появится на своей линии',
  tipPong: 'Напрягите мышцу с датчиком: линия растёт. Расслабьте: падает',
  tipEeg: 'Закройте глаза: линия ЭЭГ растёт. Откройте: падает',
  strikeTitle: 'Сила последнего рывка',
  strikeTitleReach: (reach: string): string => `Сила последнего рывка, долёт с ${reach}`,
  strikeNone: 'ждём рывок',
  strikeReaches: 'долетит',
  strikeShort: 'не долетит',
  recalibrateEmg: 'Перекалибровать ЭМГ',
  recalibrateEeg: 'Перекалибровать ЭЭГ',
  recalibrateSensor: (n: number): string => `Датчик ${n} заново`,
  recalibratePlayer: (n: number): string => `Повторить: игрок ${n}`,
  proceed: 'Дальше к игре',
  noSignal: 'Ждём сигнал…',
  axisNow: '0 с',
  axisAgo: (s: number): string => `−${s} с`,
  burstLabel: 'отметка',
  sensorsLabel: 'Датчики',
  sensorWord: 'Датчик',
  sensorGaveUp: 'связь не восстановилась',
  sensorNames: {
    eeg: 'Датчик ЭЭГ',
    emg: 'Датчик ЭМГ',
    emg_left: 'Датчик игрока 1',
    emg_right: 'Датчик игрока 2',
  } as Record<string, string>,
  sensorState: {
    connected: 'подключён',
    ok: 'подключён',
    live: 'подключён',
    connecting: 'подключаем',
    searching: 'поиск',
    disconnected: 'отключён',
    lost: 'отключён',
    failed: 'не найден',
    not_found: 'не найден',
    missing: 'не найден',
    emulated: 'эмуляция',
  } as Record<string, string>,
}

/** Причины недействительного сигнала по протоколу моста → подписи на графике. */
export const REASONS: Record<string, string> = {
  artifact: 'артефакт',
  no_contact: 'нет контакта',
  disconnected: 'нет контакта',
  stale: 'нет данных',
  not_calibrated: 'не откалиброван',
}
export const REASON_UNKNOWN = 'нет данных'

/** Программа повязки на стенде дартса: что с ней и что сделать. */
export const NEUROPLAY = {
  title: 'NeuroPlayPro',
  open: 'Открыть NeuroPlayPro',
  filtered: 'В NeuroPlayPro выключите фильтрацию данных в LSL',
  noStream: 'Поток не найден: в NeuroPlayPro подключите повязку и включите передачу LSL',
  phase: {
    not_installed:
      'NeuroPlayPro не установлена на этом компьютере. Запустите установщик стенда ещё раз или поставьте программу вручную.',
    starting: 'Запускаем NeuroPlayPro',
    stopped: 'NeuroPlayPro закрыта',
    manual: 'Подключите повязку и включите передачу LSL в самой NeuroPlayPro',
    searching: 'NeuroPlayPro ищет повязку: включите её',
    choose: 'Найдено несколько повязок: выберите нужную в NeuroPlayPro',
    connecting: 'Подключаем повязку',
    connected: 'Повязка подключена',
  } as Record<string, string>,
}
