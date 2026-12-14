# Neurotlon Kit для Unity

Готовые куски, чтобы в Unity-игре писать только геймплей: чтение `--launch`, клиент BCI-моста, проверка готовности калибровки, запись `result.json`. Без внешних пакетов, JSON — через `JsonUtility`. Контракт — [`shared/game-launch.md`](../../../shared/game-launch.md) и [`shared/bridge-protocol.md`](../../../shared/bridge-protocol.md); общая инструкция — [`games/README.md`](../../README.md).

Кит проверен в Unity 6000.6.9f1: компилируется без ошибок, собранный пример проходит `neurotlon-game-check` для дартса и понга. В CI Unity нет, поэтому после правок C# соберите пример и прогоните проверку вручную.

Unity-проект каждой игры лежит в `games/unity/<игра>/` и подключает кит как `"ru.neurotlon.kit": "file:../../NeurotlonKit"` в `Packages/manifest.json`. Файлы `.meta` кита хранятся в git: без них пакет по `file:` не подключится.

| Файл | Что делает |
|---|---|
| `NeurotlonProtocol.cs` | Константы: сигналы, шаги калибровки (контракт моста), статусы. Сверяются со схемами тестом |
| `NeurotlonLaunch.cs` | Читает и проверяет `launch.json` из `--launch <путь>`; `Signals` (`launch.signals`) и настройки правил (`launch.rules`) |
| `NeurotlonBridge.cs` | Клиент моста: TCP в фоновом потоке, последнее значение сигнала, `eyes_closed` у `eeg` (`EyesClosed`), события `burst` и силы `strike`, возможности моста (`hello.features`), список откалиброванных сигналов (`hello.calibrated`, `Calibrated(signal)`), потеря связи, переподключение. Игра мосту ничего не отправляет |
| `NeurotlonSensorLink.cs` | Замечания о потоке датчиков из `sensor` (`quality`, `gave_up`) и строка о датчике мышцы |
| `NeurotlonReadiness.cs` | Готовность калибровки: какие сигналы игры не откалиброваны (`Uncalibrated`), потеря калибровки по `not_calibrated` (`CalibrationLost`, `NeurotlonCalibrationWatch`), тексты причин `aborted` |
| `NeurotlonResult.cs` | Проверка правил и атомарная запись `result.json` (`finished` / `aborted`) |
| `NeurotlonGame.cs` | Пример `MonoBehaviour`: всё вместе плюс обучение, проба, отсчёт, таймер, Esc, пауза при потере датчика |
| `NeurotlonControl.cs` | Когда управление игрока действует (`ControlAllowed`) и когда накопленные рывки выбрасываются |
| `NeurotlonTrial.cs` | Ход пробы возможностей без Unity: таймер, досрочное окончание (с ЭЭГ не раньше 30 с), параметр `--trial-seconds` |
| `NeurotlonStrike.cs` | `IStrikeSource` (рывок с силой 0…1) и помощники `NeurotlonStrike.Reaches` / `Power01` |
| `NeurotlonBridgeStrikeSource.cs` | `IStrikeSource` поверх моста: сила из `strike`, без него временная оценка по уровню |

## Подключение шаг за шагом

1. **Пакет.** Unity 2021.3 или новее. `Window → Package Manager → + → Add package from disk…` и выберите `games/unity/NeurotlonKit/package.json`. Либо скопируйте папку `NeurotlonKit` в `Packages/` проекта.
2. **Сцена.** Создайте пустой `GameObject`, добавьте компонент `NeurotlonGame` (или свой наследник). Камеру и графику делайте как обычно.
3. **Геймплей.** Наследуйтесь от `NeurotlonGame` и переопределите методы, остальное уже работает:

   ```csharp
   public class DartsGame : NeurotlonGame
   {
       protected override void OnGameStart() { /* игра началась после отсчёта */ }

       protected override void OnGameUpdate(float dt)
       {
           float? relax = Bridge.Value("eeg");   // null: сигнала сейчас нет, очков не давать
           float? force = Bridge.Value("emg");
           // ...ваша механика...
       }

       protected override IList<ResultEntryData> BuildResult()
       {
           return new List<ResultEntryData> { NeurotlonResult.Completed(Launch.Participants[0].code, points) };
       }
   }
   ```

   В понге игрок с `side == "left"` управляется сигналом `emg_left`, с `"right"` — `emg_right` (`Launch.SignalOf(participant)`). В `BuildResult` у обоих `wins`: 1 у победителя, 0 у проигравшего.
   Необязательные подробности записи (только `completed`): в футболе `components = new ResultComponents { snake, goal }` (сумма равна `points`; футбол кита при срезе лимитом снимает лишнее сначала с ворот, потом со змейки), в понге `sets = new[] { new[] { свои, соперника }, ... }` по порядку сетов (у двух участников зеркально, `points` — сумма своих очков, `wins: 1` у выигравшего больше сетов). `JsonUtility` вложенные массивы не пишет, поэтому JSON результата кит собирает сам.

   **Сигналы и правила.** `Launch.Signals` — чем игра пользуется на деле, по этому перечню кит ждёт подключения, проверяет калибровку и потерю датчика: дартс `eeg` и `emg`, понг `emg_left` и `emg_right`, футбол `emg_left` и `emg_right` (два датчика) или `emg` (один; также при старом наборе `eeg`, `emg` и без `launch.signals`: `eeg` футболу не нужен). Недопустимый набор `signals` — ошибка `launch.json`. Настройки `launch.rules`: `Launch.PongPointsToWin`, `PongSets`, `DartsThrows`, `FootballGoalBalls`, `FootballElementLimitSeconds`; нет поля, 0 или значение вне границ — значение по умолчанию из схемы. Исключение — `Launch.ReachForce` (дартс, футбол): нет поля или не число — 0,6, значение вне 0,35…0,9 (в том числе 0) приводится к ближайшей границе. `Launch.CircleHoldSeconds` и `Launch.CircleExpandSeconds` (дартс, `rules.circle_hold_s` 0…5 с, по умолчанию 1; `rules.circle_expand_s` 1…10 с, по умолчанию 3) устроены так же. `rules.single_sensor` на режим не влияет: его задаёт `signals`, а без `emg_left` и `emg_right` датчик и так один. Применяйте настройки в `OnLaunchLoaded()` (зовётся один раз, после чтения `launch.json`).

   В дартсе и футболе `points` не больше `Launch.MaxPoints` (лимит очков за секцию из `launch.json`, 0 — лимита нет): иначе `NeurotlonResult.WriteFinished` бросит `NeurotlonResultException`; так же с `components.goal` больше `Launch.FootballGoalBalls`. В понге лимита нет; если соперник `not_completed` (техническая победа), у победителя `completed` и `wins: 1` сеты могут быть неполными: зеркальность и большинство проверяются, только когда доиграли оба. `points` — `int`: очки только целые.

   **Плавное завершение.** `result.json` пишется сразу по `FinishGame()` (или по таймеру), а картинка доигрывается: `OutroSeconds` (по умолчанию 0) без затемнения идёт `DrawOutro()` (исход последнего действия), затем надпись `FinishedMessage()` 2 с, и всё это время зовётся `OnFinishedUpdate(dt)`: мяч докатывается, манекен ходит. Очки и результат при доигрывании менять нельзя. Прерванная игра (`aborted`) не доигрывается.

   Если игра может идти дольше таймера (золотой мяч в понге), переопределите `ExtendBeyondTime()` (вернуть `true`, пока игра не закончена) и завершите её сами через `FinishGame()`. Надпись после окончания — `FinishedMessage()`, текст таймера — `TimerText()`; если игра рисует таймер сама (в своей плашке), переопределите `DrawsOwnTimer` и верните `true`, тогда кит свой таймер не рисует.

   Порядок стадий: подключение и проверка готовности калибровки, обучение, проба, отсчёт, игра (`Connecting → Tutorial → Trial → Countdown → Playing`). Калибровку проводит лаунчер, в ките её нет.

   **Управление (`ControlAllowed`).** Действует в попытке шага обучения (после Enter), в пробе и в игре. Не действует при подключении, на карточке шага, пока показано «Готово», в отсчёте, на паузе (потеря датчика, «Прервать игру?»), после конца игры и в переходах самой игры (`InGameTransition`: в понге карточка матча, объявление сета и конец матча; в футболе заставка и итог элемента и «Попробуйте ещё раз»). Пока не действует, игра не двигает и не бросает, а кит каждый кадр зовёт `Bridge.ResetControl`: очередь `burst` выбрасывается, источник рывка забывает начатое и взвод порога. То же в первый разрешённый кадр: нужен новый рывок, удерживаемое напряжение не срабатывает.

   Обучение:
   - `TutorialSteps()` возвращает подсказки: по одной на механику (1-2 строки), игрок пробует механики по очереди. Каждая подсказка сначала крупная карточка по центру с строкой «Нажмите Enter, чтобы начать»: она не исчезает по времени, механика на ней не считается, сцена и камера живут. После Enter идёт попытка с компактной панелью (`TutorialHintArea`: игра может увести её в свободное место) без затемнения. Enter не действует 0,5 с после появления карточки и после начала попытки (`EnterGuardSeconds`). Для показа и проверки без человека служебный параметр `--tutorial-read-seconds N` (N > 0: карточка закрывается сама через N с). Таймаут попытки и «Позовите волонтёра» считаются только в попытке; ожидание на карточке входит в 6 минут подготовки дартса и футбола.
   - `OnTutorialStepStart(i)` готовит песочницу шага (отдельные правила, очки не идут в результат); `OnTutorialTryStart(i)` зовётся, когда карточку закрыли (Enter) и при каждом повторе: сбрасывайте счётчики условия; `OnTutorialUpdate(i, dt)` зовётся каждый кадр (картинка и камера живут и при чтении) и возвращает `true`, когда механика сработала (условия шага копятся только пока `ControlAllowed`); `DrawTutorial(i)` рисует игровые элементы под подсказкой; `OnTutorialEnd()` убирает песочницу.
   - Шаг: 20 с на попытку (`TutorialStepTimeout`), не получилось: шаг начинается заново, после двух неудач «Позовите волонтёра»; если часть шага получилась, зовите `NoteTutorialProgress()`: неудачи забываются, время попытки идёт заново. Enter у волонтёра во время попытки пропускает шаг (`TutorialStepSkippable`). Шаги-проверки («попади сам») возвращают `false`: их пропустить нельзя, заголовок «ПРОВЕРКА», при неудаче волонтёр может только завершить игру (Esc, Enter, причина `aborted`: «демо-проверка не пройдена»). Логика хода обучения без Unity: `NeurotlonTutorial`.
   - Общие формулировки (напрячь, расслабить, резко напрячь, «мышца с датчиком», «Датчик 1 (влево)», «Датчик 2 (вправо)», тексты пробы) лежат в `NeurotlonTexts`; не пишите «рука», «кулак» и названия части тела в играх. Подпись счёта и поля под числа: `NeurotlonHud` (число растёт влево, без переноса).
   - Служебные параметры для показа: `--tutorial-min N` (шаг не засчитывается раньше N с).

   Проба возможностей (после обучения, игрок свободно играет; на экране это «Тренировка»):
   - `HasTrial` (по умолчанию `true`); длительность `TrialSeconds` (60 с), служебный параметр `--trial-seconds N` (`0`: без пробы). Волонтёр заканчивает пробу раньше клавишей Enter.
   - `OnTrialStart()` заводит отдельные правила (очки пробы в результат не идут), `OnTrialUpdate(float dt)` зовётся каждый кадр, `DrawTrial()` рисует игровые элементы, `OnTrialEnd()` убирает песочницу.
   - Для игрока и волонтёра проба называется тренировкой: слово «проба» на экране не пишут. Плашку «ТРЕНИРОВКА: очки не идут», «осталось N с · Enter: начать игру» кит рисует сам; если игра пишет «Тренировка» на плашке счёта (`ShowsPracticeLabel`), остаётся одна строка «Очки не идут · осталось N с · Enter: начать игру». Где плашка стоит, задаёт `TrialBannerHeight` (доля высоты экрана, где центр, по умолчанию 0,17).
   - Потеря датчика ставит пробу на паузу, как другие этапы; время пробы на паузе не идёт.
   - Если `eeg` есть в `launch.signals`, пробу нельзя закончить по Enter раньше 30 с (или раньше её конца, если она короче): вместо «Enter: …» стоит «Закончить можно через N с».

   Предохранители:
   - предохранители по времени есть только у игр с ограничением по времени (дартс, футбол), решает `NeurotlonGame.FuseFor`;
   - подготовка (обучение, проба, отсчёт) не дольше `PrepLimitSeconds` (360 с), иначе `aborted`;
   - вся игра не дольше `duration_s + HardLimitAfterDurationSeconds` (405 с), иначе результат пишется сразу;
   - игра без ограничения по времени (понг, `HasTimeLimit == false`) по времени не обрывается вовсе: ни в подготовке, ни в зачётной части. Прервать её может волонтёр (Esc), а сама она кончается `aborted` только без моста или калибровки и при потерянном датчике. `TimeLeft` при этом идёт как обычно: чтобы игра не закончилась по таймеру, нужен ещё `ExtendBeyondTime()`;
   - у лаунчера свой срок на зависшую игру (`duration_s + 420` с; для понга его увеличивает новый лаунчер), у `neurotlon-game-check` свой (`duration_s + --grace-s`).

   Для своих надписей поверх картинки используйте `OutlinedLabel(rect, text, style)`: она рисует тёмную обводку, и текст читается на любом фоне (обводка гаснет вместе с надписью). Служебные экраны кита (отсчёт, пауза, окончание) идут на затемнении экрана.

   **Резкое сокращение (`burst`).** Дартс и футбол запускают бросок и удар по событию, а не по порогу уровня:

   ```csharp
   if (!Bridge.BurstSupported) { /* старый мост: запасной путь по уровню emg */ }
   if (!ReadyToThrow) Bridge.DiscardBursts("emg");        // каждый кадр, пока игра не готова: события не копятся
   else if (Bridge.TryTakeBurst("emg")) { /* бросок */ }  // забирает одно свежее событие
   ```

   - `bool TryTakeBurst(string signal)` (и с `out int seq`) — `true`, если есть свежее необработанное событие; забирает ровно одно. Событие старше `StaleSeconds` (0,5 с по времени получения) считается устаревшим и выбрасывается.
   - `void DiscardBursts(string signal)` — выбросить накопленные события; зовите каждый кадр, пока игра не готова к броску или удару.
   - `bool StrikeSupported`, `float? StrikeForce(string signal, int seq)` — сила сокращения из сообщения `strike` с тем же `seq`, что у `burst`; `null`, пока не пришла. Дубли и старые `seq` отбрасываются, при `hello` и обрыве связи силы забываются (`BurstGeneration` растёт).
   - `bool BurstSupported` — мост объявил `burst` в последнем `hello`. `bool Supports(string feature)` проверяет любую функцию (`NeurotlonProtocol.FeatureBurst`, `FeatureEmgCycle`, `FeatureEyesClosed`).
   - `bool EyesClosed` — `eyes_closed` последнего действительного отсчёта `eeg`; нет поля или отсчёт недействителен: `false`. `TryTakeBurst(signal, out seq, out eyesClosed)` говорит, были ли глаза закрыты, когда пришло событие; `IStrikeSource` с `IgnoreWithEyesClosed = true` (дартс) такие рывки не засчитывает.
   - Принимается только `seq` больше последнего для сигнала и `t_ms` не меньше последнего: дубль и старое событие отбрасываются. При новом `hello` и при потере связи `seq` и очередь сбрасываются. В очереди не больше `MaxBursts` (8) событий на сигнал.
   - Для проверки без сокета: `new NeurotlonBridge(host, port, () => секунды)` и `ApplyLine(json)` подают строки моста прямо в разбор; тесты кита лежат в `Darts/Assets/Tests/EditMode` (`NeurotlonBridgeBurstTests`, `NeurotlonBridgeStrikeTests`, `NeurotlonLaunchRulesTests`, `NeurotlonStrikeTests`, `NeurotlonTrialTests`, `NeurotlonReadinessTests`, `NeurotlonSensorLinkTests`; профили игр: `FootballReadinessTests`, `PongReadinessTests`).

   **Рывок с силой.** Бросок и удар, сила которых важна, берите через `IStrikeSource`:

   ```csharp
   // onLevel, offLevel: пороги уровня для моста без burst; сигналов может быть несколько
   IStrikeSource strikes = new NeurotlonBridgeStrikeSource(Bridge, NeurotlonStrike.DefaultOnLevel,
       NeurotlonStrike.DefaultOffLevel, "emg_left", "emg_right") { StrikeTimeoutSeconds = 1f };
   float? force = strikes.Poll(dt, ready);                          // каждый кадр
   if (force.HasValue && NeurotlonStrike.Reaches(force.Value, minForce))
       Fire(NeurotlonStrike.Power01(force.Value, minForce));        // 0 на пороге, 1 при максимуме
   ```

   - `Poll` отдаёт силу 0…1 один раз на рывок, не раньше чем он обработан; пока `ready == false`, события выбрасываются и накопление сбрасывается. Перерыв в опросе дольше `StaleSeconds` (пауза игры) тоже сбрасывает начатое.
   - `minForce`: порог долёта и докатывания, дартс и футбол берут его из `Launch.ReachForce` (`launch.rules.reach_force`: доля личного максимума, 0,35…0,9, по умолчанию 0,6; константы `NeurotlonProtocol.ReachForce*`). Порог срабатывания рывка ниже и от него не зависит, поэтому распознанный, но слабый рывок бывает: он виден как недолёт. `Power01` растягивает силу от `minForce` до 1 на 0…1.
   - Мост с `strike`: после `burst` источник ждёт `strike` с тем же `seq` и отдаёт его `force`. Не пришёл за `StrikeTimeoutSeconds` (1 с) или связь пересоздана: действует временная оценка, рывок не теряется.
   - Мост без `strike`: временная оценка — максимум уровня сигнала за 0,3 с после рывка. У моста без `burst` рывок — подъём уровня от `offLevel` (0,2) и ниже до `onLevel` (0,25) и выше.
   - `LagSeconds` — сколько прошло от рывка до выдачи силы (дартс по нему берёт точку прицела на момент рывка). Источник сам забирает и выбрасывает события своих сигналов: не зовите для них `TryTakeBurst` параллельно.

   **Качество потока датчика мышцы.** Необязательные `quality`, `delivery` и `gave_up` сообщения `sensor` кит разбирает сам (`NeurotlonSensorLink`). Игра, вернувшая `true` из `ShowsSensorWarning` (дартс, футбол), показывает строку слева над нижней плашкой: при `bad`, `flat` или `rail` у `emg`, `emg_left`, `emg_right` из своих сигналов «Плохой сигнал датчика мышцы: позовите волонтёра», при `gave_up` «Связь с датчиком не восстановилась: позовите волонтёра». Строка уходит при `ok`, `poor` или `sensor` без `quality`; `recovering` прежнюю оценку не меняет; новый `hello` и обрыв связи её забывают. Игру она не прерывает. Строку без игры даёт `Bridge.SensorWarning(signals)`. Сообщение `electrodes` игры пропускают.

   **Калибровка и готовность.** Датчики калибрует лаунчер на своём экране до запуска игры: ЭМГ шагом `cycle`, ЭЭГ шагом `blocks` (понг: обе мышцы `cycle`). Игра калибровку не запускает и не показывает. Калибровка живёт в мосте и объявлена в `hello.calibrated`; когда игра подключилась и пришёл `hello`, кит проверяет (`NeurotlonReadiness.Uncalibrated`) сигналы игры (`Launch.Signals`, см. «Сигналы и правила»):

   - мост объявил `calibration_state`: каждый сигнал либо в `calibrated`, либо его датчик `emulated`, иначе сразу `aborted` («датчики не откалиброваны: пройдите калибровку в лаунчере», `NeurotlonReadiness.NotCalibratedReason`);
   - старый мост без `calibration_state`: проверки нет, игра идёт дальше;
   - во время игры `not_calibrated` в `sample` дольше 2 с (`CalibrationLostSeconds`: мост перезапустился и калибровку не восстановил) даёт `aborted` («калибровка датчиков сброшена»); обрыв связи и `stale` по-прежнему пауза `SensorLost` и 30 с.

4. **Настройки сборки** (`File → Build Settings`, `Player Settings`):
   - платформа **Windows**, Architecture x86_64, Mono или IL2CPP;
   - `Resolution and Presentation → Fullscreen Mode = Fullscreen Window`, `Run In Background` включён (кит включает его и из кода);
   - `Other Settings → Active Input Handling = Input Manager (Old)` или `Both`: кит читает Esc и Enter через `Input`. В новом проекте Unity 6 по умолчанию стоит только Input System Package, это надо переключить;
   - `Resolution and Presentation → Display Resolution Dialog = Disabled`, иначе перед игрой появится окно выбора разрешения;
   - название `.exe` укажите в `launcher.toml` (`game.command`).
5. **Сборка.** `Build` в папку, например `games/darts/`. Рядом с `.exe` появятся `*_Data` и `UnityPlayer.dll`: копировать надо всю папку.

## Проверка с эмулятором

1. Запустите мост с эмулятором (откроется окно с подсказками клавиш): `uv run neurotlon-bridge --emulate --profile darts` (для понга и футбола с двумя датчиками `--profile pong`).
2. Создайте `launch.json`. Проще всего скопировать пример из `shared/game-launch.md` и поправить `result_path` на существующую папку.
3. Запустите игру: `Darts.exe --launch C:\путь\launch.json`. В редакторе аргументы не передать: задайте переменную окружения `NEUROTLON_LAUNCH=C:\путь\launch.json` до запуска Unity Hub / редактора.
4. Автоматическая проверка контракта, которую запускает и организатор перед событием:

   ```
   uv run neurotlon-game-check --discipline darts -- games\darts\Darts.exe
   ```

   Она поднимает эмулированный мост, запускает `.exe` так же, как лаунчер, и проверяет подключение, калибровку, выход вовремя и `result.json`. Для дартса и футбола требуется реакция на `burst`: мост эмулятора присылает события во время игры, а игра, которая не набрала ни одного очка, получает FAIL.

## Правила, которые нельзя нарушать

- Время игры берите из `Launch.DurationSeconds`, не из своих констант. По истечении записывайте результат и выходите.
- Результат — только через `NeurotlonResult` (временный файл и переименование, правила как у сервера). Выход с кодом 0 (`Application.Quit(0)`).
- В игре не должно быть ФИО и любых данных, кроме `code` и `display_name`.
- Датчик потерян: пауза и ожидание, через 30 с `aborted`. Пример уже так делает.
- Мост читается в фоновом потоке, а разбирается в главном: вызывайте `Bridge.Pump()` каждый кадр (в `NeurotlonGame` это сделано).
