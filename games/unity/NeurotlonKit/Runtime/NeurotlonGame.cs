using System.Collections.Generic;
using UnityEngine;

namespace Neurotlon
{
    // Пример игры: положите на пустой GameObject в сцене. Это отправная точка, как neurotlon_games.template.
    //
    // Что делает: шкала сигнала, очки копятся, пока значение больше Threshold (по секунде на сигнал).
    // Сигналы берутся из Launch.Signals (дартс: eeg + emg; футбол: emg или emg_left + emg_right; понг: emg_left +
    // emg_right, побеждает набравший больше).
    //
    // Что заменить в настоящей игре: OnGameStart / OnGameUpdate (механика, читайте Bridge.Value(...)),
    // BuildResult (очки и победитель). Подключение к мосту, проверку калибровки, обучение, пробу, отсчёт, таймер, Esc,
    // потерю датчика и запись result.json делает этот класс.
    //
    // Калибровку датчиков проводит лаунчер до запуска игры; игра её не проводит, а проверяет готовность
    // (NeurotlonReadiness) и без неё сразу пишет aborted.
    //
    // Порядок: подключение и проверка готовности → обучение (TutorialSteps) → проба возможностей (HasTrial, OnTrialUpdate) →
    // отсчёт → игра. Очки обучения и пробы в результат не попадают: игра сама заводит для них отдельное состояние.
    public class NeurotlonGame : MonoBehaviour
    {
        public enum Stage { Connecting, Tutorial, Trial, Countdown, Playing, SensorLost, ConfirmAbort, Finished }

        public const float ConnectTimeoutSeconds = 15f;
        public const float CountdownSeconds = 3f;
        public const float LostAbortSeconds = 30f;
        public const float FinishShowSeconds = 2f;
        public const float FailureShowSeconds = 3f;         // «Игра прервана» и «Игра не запустилась» до закрытия
        public const float ConfirmGuardSeconds = 0.5f;      // после открытия «Прервать игру?» клавиши не действуют
        public const float Threshold = 0.6f;
        public const float TutorialStepSeconds = NeurotlonTutorial.StepSeconds;     // на одну попытку шага обучения
        public const float TrialSeconds = NeurotlonTrial.DefaultSeconds;           // проба возможностей после обучения
        public const float PrepLimitSeconds = 360f;                // обучение, проба и отсчёт вместе: не больше 6 минут
        public const float HardLimitAfterDurationSeconds = 405f;   // лаунчер убивает игру через duration_s + 420 с: уходим раньше

        public NeurotlonLaunch Launch { get; private set; }
        public NeurotlonBridge Bridge { get; private set; }
        public Stage CurrentStage { get; private set; }
        public float TimeLeft { get; private set; }
        public bool LaunchFailed { get; private set; }      // нет launch.json: на экране только сообщение
        public bool QuitRequested { get; private set; }     // игра попросила приложение закрыться

        readonly Dictionary<string, float> levels = new Dictionary<string, float>();
        readonly Dictionary<string, float> points = new Dictionary<string, float>();
        readonly Dictionary<string, float> peaks = new Dictionary<string, float>();
        Stage resumeStage = Stage.Playing;      // куда вернуться из паузы без датчика
        Stage confirmReturn = Stage.Playing;    // куда вернуться из «Прервать игру?» (это может быть и пауза без датчика)
        float waited;
        float countdownLeft;
        float lostFor;
        float finishedFor;
        float confirmFor;               // сколько открыто «Прервать игру?»
        float startedAt;                // Time.realtimeSinceStartup при запуске: от него считаются предохранители
        bool prepDone;                  // зачётная часть уже началась: лимит подготовки больше не действует
        string[] tutorialTexts = new string[0];
        NeurotlonTutorial tutorial;
        NeurotlonTrial trial;
        bool aborted;
        readonly NeurotlonCalibrationWatch calibrationWatch = new NeurotlonCalibrationWatch();
        readonly NeurotlonControl control = new NeurotlonControl();
        List<string> lostNames = new List<string>();
        GUIStyle big, medium, small, tutorialStyle;

        // строка о датчике мышцы: слева над нижней плашкой игры (доли экрана: левый край, ширина, центр по высоте)
        const float SensorWarningLeft = 0.02f;
        const float SensorWarningWidth = 0.27f;
        const float SensorWarningHeight = 0.80f;

        void Start()
        {
            Application.runInBackground = true; // иначе при потере фокуса игра встанет и мост оборвёт связь
            Application.targetFrameRate = 60;
            try
            {
                Launch = NeurotlonLaunch.FromCommandLine();
            }
            catch (NeurotlonLaunchException e)
            {
                // без launch.json писать результат некуда: ошибка в лог, сообщение на экране и потом код выхода 2
                Debug.LogError("Нейротлон: " + e.Message);
                LaunchFailed = true;
                return;
            }
            Screen.fullScreen = Launch.Fullscreen;
            Bridge = new NeurotlonBridge(Launch.BridgeHost, Launch.BridgePort);
            Bridge.Start();
            OnLaunchLoaded();
            TimeLeft = Launch.DurationSeconds;
            startedAt = Time.realtimeSinceStartup;
            countdownLeft = CountdownSeconds;
            foreach (var signal in Launch.Signals)
            {
                levels[signal] = 0f;
                points[signal] = 0f;
                peaks[signal] = 0f;
            }
            CurrentStage = Stage.Connecting;
        }

        void OnDestroy()
        {
            if (Bridge != null) Bridge.Dispose();
        }

        void Update()
        {
            if (LaunchFailed) TickLaunchFailed(Time.unscaledDeltaTime);
            if (Launch == null) return;
            Bridge.Pump();
            float dt = Time.unscaledDeltaTime;
            bool confirming = HandleConfirmKeys(Input.GetKeyDown(KeyCode.Escape), Input.GetKeyDown(KeyCode.Return), dt);
            CheckFuses();
            WatchCalibration(dt);
            // кадр с открытым окном этапы не ведут: Enter «играть дальше» не должен заодно пропустить шаг или пробу
            if (!confirming) switch (CurrentStage)
            {
                case Stage.Connecting: TickConnecting(dt); break;
                case Stage.Tutorial: TickTutorial(dt); break;
                case Stage.Trial: TickTrial(dt); break;
                case Stage.Countdown: TickCountdown(dt); break;
                case Stage.Playing: TickPlaying(dt); break;
                case Stage.SensorLost: TickLost(dt); break;
                case Stage.Finished: TickFinished(dt); break;
            }
            SyncControl();
        }

        // --- управление ---

        // Действует ли управление игрока сейчас (правило в NeurotlonControl). Всё, что зависит от игрока (ракетки, мяч,
        // бросок, удар, условия шага), игра делает только при true; картинка и камера живут всегда.
        protected bool ControlAllowed
        {
            get
            {
                var phase = tutorial != null ? tutorial.State : NeurotlonTutorial.Phase.Finished;
                return NeurotlonControl.Allows(CurrentStage, phase, InGameTransition);
            }
        }

        // Переход внутри самой игры (карточка, объявление), когда управление тоже не действует.
        protected virtual bool InGameTransition { get { return false; } }

        // Зовётся перед игровыми методами кадра и в конце кадра: рывки из запрещённого времени не доживают до разрешённого.
        void SyncControl()
        {
            if (control.Sync(CurrentStage, TutorialIndex, ControlAllowed)) Bridge.ResetControl(Launch.Signals);
        }

        // --- что реализует игра ---

        // launch.json прочитан, клиент моста создан (hello ещё не пришёл): примените настройки запуска (Launch.Signals,
        // правила). Зовётся один раз, до обучения.
        protected virtual void OnLaunchLoaded() { }

        protected virtual void OnGameStart() { }

        // Механика: dt в секундах, значения сигналов — Bridge.Value(имя) (null, пока значение недействительно). Зовётся и в
        // переходах игры (InGameTransition): тогда ControlAllowed == false.
        protected virtual void OnGameUpdate(float dt)
        {
            foreach (var signal in Launch.Signals)
            {
                float? value = Bridge.Value(signal);
                levels[signal] = value ?? 0f;
                if (value == null) continue;
                peaks[signal] = Mathf.Max(peaks[signal], value.Value);
                if (value.Value > Threshold) points[signal] += dt;
            }
        }

        // --- обучение ---

        // Подсказки обучения: по одной на механику (1-2 строки), игрок пробует механики по очереди. Пустой список: обучения нет.
        // Общие формулировки (напрячь, расслабить) берите из NeurotlonTexts.
        protected virtual string[] TutorialSteps() { return new string[0]; }

        // Шаг обучения начался (первый раз или заново после неудачи за TutorialStepSeconds): заведите песочницу под механику
        // шага. Очки песочницы в результат не идут.
        protected virtual void OnTutorialStepStart(int index) { }

        // Каждый кадр обучения, в том числе пока подсказку читают и пока показано «Готово» (картинка и камера живут всегда):
        // двигайте песочницу и верните true, когда механика шага сработала. Результат учитывается только в попытке; пока
        // ControlAllowed == false, от игрока в песочнице ничего не зависит и условия шага не копятся.
        protected virtual bool OnTutorialUpdate(int index, float dt) { return false; }

        // Началась попытка шага (чтение закончилось или повтор): сбросьте счётчики условия шага.
        protected virtual void OnTutorialTryStart(int index) { }

        // Можно ли пропустить шаг клавишей Enter. Шаги-проверки («попади сам») нельзя: при неудаче «Позовите волонтёра»,
        // волонтёр может только завершить игру (Esc, ещё раз Esc).
        protected virtual bool TutorialStepSkippable(int index) { return true; }

        // Секунд на одну попытку шага (не получилось: шаг начинается заново).
        protected virtual float TutorialStepTimeout(int index) { return NeurotlonTutorial.StepSeconds; }

        // Часть шага получилась (шаг ещё не засчитан): см. NeurotlonTutorial.NoteProgress. Продвижений в шаге должно быть
        // конечное число.
        protected void NoteTutorialProgress()
        {
            if (tutorial != null) tutorial.NoteProgress();
        }

        // Где стоит «Позовите волонтёра»: доля высоты экрана, где центр надписи, выше нижних шкал (игра уводит её с мяча).
        protected virtual float VolunteerCallHeight { get { return 0.70f; } }

        // Нарисовать игровые элементы шага (шкалы и т. п.) под подсказкой. Фон не затемняется: сцена остаётся видна.
        protected virtual void DrawTutorial(int index) { }

        // Обучение закончилось: уберите песочницу.
        protected virtual void OnTutorialEnd() { }

        // Шаг, который сейчас идёт (для игр, которым нужно знать, что показано).
        protected int TutorialIndex { get { return tutorial != null ? tutorial.Index : 0; } }

        // --- проба возможностей ---

        // Есть ли проба после обучения: игрок свободно пробует игру TrialSeconds, очки не идут. Волонтёр заканчивает её
        // раньше клавишей Enter (с ЭЭГ не раньше NeurotlonTrial.EegMinSeconds).
        // Служебный параметр --trial-seconds N меняет длительность (0: без пробы).
        protected virtual bool HasTrial { get { return true; } }

        // Проба началась: заведите отдельные правила (не те, что пойдут в результат).
        protected virtual void OnTrialStart() { }

        // Каждый кадр пробы (на паузе не зовётся): читайте сигналы, двигайте песочницу (с учётом ControlAllowed).
        protected virtual void OnTrialUpdate(float dt) { }

        // Нарисовать игровые элементы пробы. Плашку с остатком времени и подсказкой про Enter кит рисует поверх.
        protected virtual void DrawTrial() { }

        // Проба закончилась (время вышло или Enter): уберите песочницу.
        protected virtual void OnTrialEnd() { }

        // Что писать на плашке счёта вместо очков: в обучении «Обучение», в пробе «Тренировка».
        protected string NoScoreLabel { get { return CurrentStage == Stage.Tutorial ? NeurotlonTexts.Learning : NeurotlonTexts.Practice; } }

        // Игра прервана (result.json с aborted), а не доиграна.
        protected bool Aborted { get { return aborted; } }

        // Сколько секунд отсчёта осталось: для табло, которое не видит надписей кита.
        protected float CountdownLeft { get { return countdownLeft; } }

        // Виден ли на этом окне экран игрока. false (вид зрителей на одном экране): кит не рисует поверх ничего,
        // всё нужное зрителям игра показывает сама в сцене.
        protected virtual bool ShowsPlayerScreen { get { return true; } }

        // Название датчика сигнала для экрана паузы.
        protected virtual string SensorName(string signal)
        {
            if (signal == NeurotlonProtocol.SignalEmgLeft) return NeurotlonTexts.Sensor1;
            if (signal == NeurotlonProtocol.SignalEmgRight) return NeurotlonTexts.Sensor2;
            return signal == NeurotlonProtocol.SignalEeg ? NeurotlonTexts.SensorHead : NeurotlonTexts.SensorMuscle;
        }

        // Названия потерянных сейчас датчиков, по одному в строке.
        protected string LostSensorNames()
        {
            var names = new List<string>();
            foreach (var signal in lostNames) names.Add(SensorName(signal));
            return string.Join("\n", names.ToArray());
        }

        // Где стоит цифра отсчёта: доля высоты экрана, где её центр (подпись над ней).
        protected virtual float CountdownHeight { get { return 0.5f; } }

        // Где стоит плашка пробы: доля высоты экрана, где её центр. По умолчанию под верхней плашкой игры.
        protected virtual float TrialBannerHeight { get { return 0.17f; } }

        // Ограничено ли время игры. false (понг: матч идёт до победы): по времени игра не обрывается вовсе, ни в подготовке
        // (PrepLimitSeconds), ни в зачётной части (HardLimitAfterDurationSeconds). Прервать её может волонтёр (Esc), а сами
        // по себе — только отсутствие моста или калибровки и потерянный датчик.
        protected virtual bool HasTimeLimit { get { return true; } }

        // Показывать ли строку о плохом потоке датчика мышцы (дартс, футбол). Игру она не прерывает.
        protected virtual bool ShowsSensorWarning { get { return false; } }

        // Время вышло, а игра ещё не закончена (например, золотой мяч в понге): верните true и завершите
        // игру сами через FinishGame(). По умолчанию игра заканчивается вместе с таймером.
        protected virtual bool ExtendBeyondTime() { return false; }

        // Закончить игру сейчас: записать результат из BuildResult и выйти. Работает только во время игры.
        protected void FinishGame()
        {
            if (CurrentStage == Stage.Playing) Finish();
        }

        // Плавное завершение. result.json пишется сразу, а картинка доигрывается: сначала OutroSeconds без затемнения и
        // надписи кита (DrawOutro: исход последнего действия), потом надпись FinishedMessage на FinishShowSeconds. Всё это
        // время зовётся OnFinishedUpdate: мир не замирает. Прерванная игра (aborted) не доигрывается.
        protected virtual float OutroSeconds { get { return 0f; } }

        protected virtual void OnFinishedUpdate(float dt) { }

        protected virtual void DrawOutro() { DrawGame(); }

        public enum EndStage { Outro, Message, Quit }

        // Что идёт через since секунд после конца игры с доигрыванием outro секунд.
        public static EndStage EndStageAt(float since, float outro)
        {
            if (since < outro) return EndStage.Outro;
            return since < outro + FinishShowSeconds ? EndStage.Message : EndStage.Quit;
        }

        bool InOutro { get { return CurrentStage == Stage.Finished && !aborted && EndStageAt(finishedFor, OutroSeconds) == EndStage.Outro; } }

        // Надпись на экране после окончания игры.
        protected virtual string FinishedMessage() { return NeurotlonTexts.GameOver; }

        // Очки по методике. Зовётся один раз, когда время вышло.
        protected virtual IList<ResultEntryData> BuildResult()
        {
            if (!Launch.IsPong)
            {
                float total = 0f;
                foreach (var pair in points) total += pair.Value;
                return new List<ResultEntryData>
                {
                    NeurotlonResult.Completed(Launch.Participants[0].code, Round(total)),
                };
            }
            var left = Launch.BySide(NeurotlonProtocol.SideLeft);
            var right = Launch.BySide(NeurotlonProtocol.SideRight);
            float l = points[Launch.SignalOf(left)], r = points[Launch.SignalOf(right)];
            float lp = peaks[Launch.SignalOf(left)], rp = peaks[Launch.SignalOf(right)];
            // при равенстве очков побеждает тот, у кого выше пик; потом левый
            bool leftWins = l > r || (l == r && lp >= rp);
            return new List<ResultEntryData>
            {
                NeurotlonResult.Completed(left.code, Round(l), leftWins ? 1 : 0),
                NeurotlonResult.Completed(right.code, Round(r), leftWins ? 0 : 1),
            };
        }

        protected virtual void DrawGame()
        {
            int i = 0;
            foreach (var signal in Launch.Signals)
            {
                i++;
                float x = Screen.width * i / (Launch.Signals.Length + 1f);
                GUI.Label(new Rect(x - 200, Screen.height * 0.25f, 400, 50), signal, medium);
                GUI.Box(new Rect(x - 150, Screen.height * 0.45f, 300, 36), GUIContent.none);
                GUI.Box(new Rect(x - 150, Screen.height * 0.45f, 300 * levels[signal], 36), GUIContent.none);
                GUI.Label(new Rect(x - 200, Screen.height * 0.6f, 400, 60),
                    "Очки: " + Mathf.FloorToInt(points[signal]), medium);
            }
        }

        // --- ход игры ---

        void TickConnecting(float dt)
        {
            if (Bridge.IsReady(Launch.Signals))
            {
                // калибровку провёл лаунчер: нет её на реальных датчиках, играть нельзя
                if (NeurotlonReadiness.Uncalibrated(Bridge, Launch.Signals).Count > 0)
                {
                    Abort(NeurotlonReadiness.NotCalibratedReason);
                    return;
                }
                BeginTutorial();
                return;
            }
            waited += dt;
            if (waited >= ConnectTimeoutSeconds) Abort("нет связи с BCI-мостом");
        }

        // Мост перезапустился и калибровку не вернул: not_calibrated в sample дольше двух секунд. Обрыв связи и stale
        // сюда не входят: это потеря датчика (SensorLost, 30 с).
        void WatchCalibration(float dt)
        {
            bool watching = CurrentStage == Stage.Tutorial || CurrentStage == Stage.Trial || CurrentStage == Stage.Countdown
                || CurrentStage == Stage.Playing || CurrentStage == Stage.SensorLost;
            if (!watching)
            {
                calibrationWatch.Reset();
                return;
            }
            if (calibrationWatch.Update(dt, NeurotlonReadiness.CalibrationLost(Bridge, Launch.Signals)))
            {
                Abort(NeurotlonReadiness.CalibrationResetReason);
            }
        }

        void BeginTutorial()
        {
            tutorialTexts = TutorialSteps() ?? new string[0];
            tutorial = new NeurotlonTutorial(tutorialTexts.Length, TutorialStepSkippable, TutorialStepTimeout);
            if (tutorialTexts.Length == 0)
            {
                BeginTrial();
                return;
            }
            tutorial.MinTrySeconds = ReadFloatArg("--tutorial-min");     // служебный параметр показа: не засчитывать сразу
            tutorial.AutoReadSeconds = ReadFloatArg(NeurotlonTutorial.ReadSecondsArg);
            tutorial.StepStarted += OnTutorialStepStart;
            tutorial.TryStarted += OnTutorialTryStart;
            CurrentStage = Stage.Tutorial;
            tutorial.Begin();
        }

        static float ReadFloatArg(string name)
        {
            string[] args = System.Environment.GetCommandLineArgs();
            for (int i = 0; i < args.Length - 1; i++)
            {
                float value;
                if (args[i] == name && float.TryParse(args[i + 1], System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out value)) return Mathf.Max(0f, value);
            }
            return 0f;
        }

        // Enter на карточке начинает попытку, во время попытки пропускает шаг; не сработала механика за 20 с, шаг начинается заново, после двух неудач просим волонтёра.
        void TickTutorial(float dt)
        {
            if (EnterLostIfNeeded(Stage.Tutorial)) return;
            if (Input.GetKeyDown(KeyCode.Return)) tutorial.PressEnter();
            if (tutorial.State != NeurotlonTutorial.Phase.Finished)
            {
                // картинка живёт и при чтении подсказки, но управление действует только в попытке
                SyncControl();
                bool worked = OnTutorialUpdate(tutorial.Index, dt);
                tutorial.Update(dt, worked && tutorial.State == NeurotlonTutorial.Phase.Trying);
            }
            if (tutorial.State == NeurotlonTutorial.Phase.Finished)
            {
                OnTutorialEnd();
                BeginTrial();
            }
        }

        void BeginTrial()
        {
            float seconds = HasTrial ? NeurotlonTrial.SecondsFromArgs(System.Environment.GetCommandLineArgs(), TrialSeconds) : 0f;
            if (seconds <= 0f)
            {
                CurrentStage = Stage.Countdown;
                return;
            }
            bool usesEeg = System.Array.IndexOf(Launch.Signals, NeurotlonProtocol.SignalEeg) >= 0;
            trial = new NeurotlonTrial(seconds, usesEeg);
            OnTrialStart();
            CurrentStage = Stage.Trial;
        }

        void TickTrial(float dt)
        {
            if (EnterLostIfNeeded(Stage.Trial)) return;
            if (!(Input.GetKeyDown(KeyCode.Return) && trial.End()))
            {
                SyncControl();
                OnTrialUpdate(dt);
                trial.Update(dt);
            }
            if (!trial.Finished) return;
            OnTrialEnd();
            CurrentStage = Stage.Countdown;
        }

        public enum Fuse { None, PrepTooLong, NeverStarted, TimeIsUp }

        // Что обрывать по настоящему времени real (секунды с запуска). Игра с ограничением по времени (дартс, футбол):
        // подготовка (обучение, проба, отсчёт) не дольше PrepLimitSeconds, вся игра не дольше
        // duration_s + HardLimitAfterDurationSeconds. Без ограничения (понг) по времени не обрывается ничего.
        public static Fuse FuseFor(bool hasTimeLimit, bool preparing, float real, float durationSeconds)
        {
            if (!hasTimeLimit) return Fuse.None;
            if (preparing && real > PrepLimitSeconds) return Fuse.PrepTooLong;
            if (real <= durationSeconds + HardLimitAfterDurationSeconds) return Fuse.None;
            return preparing ? Fuse.NeverStarted : Fuse.TimeIsUp;
        }

        // Лаунчер убивает процесс дартса и футбола на duration_s + 420 с, мы выходим раньше и пишем результат (в зачётной
        // части) или aborted (в подготовке).
        void CheckFuses()
        {
            if (CurrentStage == Stage.Finished) return;
            switch (FuseFor(HasTimeLimit, !prepDone, Time.realtimeSinceStartup - startedAt, Launch.DurationSeconds))
            {
                case Fuse.PrepTooLong: Abort("подготовка заняла больше 6 минут"); break;
                case Fuse.NeverStarted: Abort("игра не началась за отведённое время"); break;
                case Fuse.TimeIsUp: Finish(); break;
            }
        }

        void TickCountdown(float dt)
        {
            if (EnterLostIfNeeded(Stage.Countdown)) return;
            countdownLeft -= dt;
            if (countdownLeft > 0f) return;
            OnGameStart();
            prepDone = true;
            CurrentStage = Stage.Playing;
        }

        void TickPlaying(float dt)
        {
            if (EnterLostIfNeeded(Stage.Playing)) return;
            TimeLeft = Mathf.Max(0f, TimeLeft - dt);
            SyncControl();
            OnGameUpdate(dt);
            if (TimeLeft <= 0f && !ExtendBeyondTime()) Finish();
        }

        bool EnterLostIfNeeded(Stage cameFrom)
        {
            lostNames = Bridge.LostSignals(Launch.Signals);
            if (lostNames.Count == 0) return false;
            lostFor = 0f;
            resumeStage = cameFrom;
            CurrentStage = Stage.SensorLost;
            return true;
        }

        void TickLost(float dt)
        {
            lostNames = Bridge.LostSignals(Launch.Signals);
            if (lostNames.Count == 0)
            {
                CurrentStage = resumeStage;
                return;
            }
            lostFor += dt;
            if (lostFor >= LostAbortSeconds)
            {
                Abort("датчик не вернулся за 30 с: " + string.Join(", ", lostNames.ToArray()));
            }
        }

        // Пора ли закрываться после конца игры: доигранная после доигрывания и надписи, прерванная после сообщения.
        // result.json к этому времени уже записан.
        public static bool QuitDue(bool aborted, float since, float outro)
        {
            return aborted ? since >= FailureShowSeconds : EndStageAt(since, outro) == EndStage.Quit;
        }

        void TickFinished(float dt)
        {
            finishedFor += dt;
            if (QuitDue(aborted, finishedFor, OutroSeconds)) Quit(0);
            if (!aborted) OnFinishedUpdate(dt);
        }

        void TickLaunchFailed(float dt)
        {
            finishedFor += dt;
            if (finishedFor >= FailureShowSeconds) Quit(2);
        }

        void Quit(int code)
        {
            QuitRequested = true;
            Application.Quit(code);
        }

        // Esc открывает «Прервать игру?»; в нём Enter продолжает, Esc прерывает, но не раньше ConfirmGuardSeconds (двойное
        // нажатие игру не прервёт). true: в этом кадре окно было открыто, клавиши кадра уже разобраны.
        bool HandleConfirmKeys(bool escape, bool enter, float dt)
        {
            if (CurrentStage == Stage.ConfirmAbort)
            {
                confirmFor += dt;
                if (confirmFor < ConfirmGuardSeconds) return true;
                if (enter) CurrentStage = confirmReturn;
                else if (escape)
                {
                    Stage interrupted = confirmReturn == Stage.SensorLost ? resumeStage : confirmReturn;
                    bool failedTest = interrupted == Stage.Tutorial && tutorial != null && !tutorial.CanSkipNow;
                    Abort(failedTest ? "демо-проверка не пройдена" : "игра прервана оператором");
                }
                return true;
            }
            if (escape && CurrentStage != Stage.Finished)
            {
                confirmReturn = CurrentStage;
                CurrentStage = Stage.ConfirmAbort;
                confirmFor = 0f;
            }
            return false;
        }

        void Finish()
        {
            try
            {
                NeurotlonResult.WriteFinished(Launch, BuildResult());
                CurrentStage = Stage.Finished;
            }
            catch (NeurotlonResultException e)
            {
                Debug.LogError("Нейротлон: недопустимый результат игры: " + e.Message);
                Abort("недопустимый результат игры: " + e.Message);
            }
        }

        protected void Abort(string reason)
        {
            if (CurrentStage == Stage.Finished) return;
            NeurotlonResult.WriteAborted(Launch, reason);
            aborted = true;
            CurrentStage = Stage.Finished;
        }

        static int Round(float value)
        {
            return Mathf.Min(NeurotlonProtocol.ResultPointsMax, Mathf.FloorToInt(value));
        }

        // --- экран (IMGUI: без пакетов и шрифтов) ---

        void OnGUI()
        {
            if (!ShowsPlayerScreen) return;
            if (Launch == null)
            {
                EnsureStyles();
                DrawShade(new Rect(0f, 0f, Screen.width, Screen.height));
                GUI.Label(new Rect(0, 0, Screen.width, Screen.height), NeurotlonTexts.LaunchFailed + "\n" + NeurotlonTexts.CallVolunteer, medium);
                return;
            }
            EnsureStyles();
            float cx = Screen.width / 2f, cy = Screen.height / 2f;
            float s = Mathf.Clamp(Screen.height / 1080f, 0.5f, 2.5f);
            if (CurrentStage != Stage.Playing && CurrentStage != Stage.Trial && CurrentStage != Stage.Tutorial && !InOutro)          // служебные экраны читаются поверх любой картинки
            {
                GUI.color = new Color(0f, 0f, 0f, 0.62f);
                GUI.DrawTexture(new Rect(0f, 0f, Screen.width, Screen.height), Texture2D.whiteTexture);
                GUI.color = Color.white;
            }
            switch (CurrentStage)
            {
                case Stage.Connecting:
                    Label(cx, cy, NeurotlonTexts.Connecting, big);
                    break;
                case Stage.Tutorial:
                    DrawTutorial(tutorial.Index);
                    DrawTutorialBanner();
                    break;
                case Stage.Trial:
                    DrawTrial();
                    DrawTrialBanner();
                    break;
                case Stage.Countdown:
                    float digit = Screen.height * CountdownHeight;
                    Label(cx, digit - 100f * s, NeurotlonTexts.CountdownTitle, medium);
                    Label(cx, digit, Mathf.Max(1, Mathf.CeilToInt(countdownLeft)).ToString(), big);
                    break;
                case Stage.Playing:
                    DrawGame();
                    if (!DrawsOwnTimer) Label(cx, 40, TimerText(), big);
                    break;
                case Stage.SensorLost:
                    Label(cx, cy - 130f * s, NeurotlonTexts.SensorLostTitle, big);
                    Label(cx, cy - 30f * s, LostSensorNames(), medium);
                    Label(cx, cy + 70f * s, NeurotlonTexts.CallVolunteer, medium);
                    Label(cx, cy + 140f * s, NeurotlonTexts.SensorLostCountdown(LostAbortSeconds - lostFor), medium);
                    break;
                case Stage.ConfirmAbort:
                    Label(cx, cy - 60, NeurotlonTexts.ConfirmAbortTitle, big);
                    Label(cx, cy + 50, NeurotlonTexts.ConfirmAbortKeys, medium);
                    break;
                case Stage.Finished:
                    if (InOutro) DrawOutro();
                    else Label(cx, cy, aborted ? NeurotlonTexts.GameAborted + "\n" + NeurotlonTexts.CallVolunteer : FinishedMessage(), big);
                    break;
            }
            DrawSensorWarning();
        }

        // Пока идёт обучение, проба, отсчёт, игра или пауза без датчика; в стороне от центра и других надписей.
        void DrawSensorWarning()
        {
            if (!ShowsSensorWarning) return;
            if (CurrentStage != Stage.Tutorial && CurrentStage != Stage.Trial && CurrentStage != Stage.Countdown
                && CurrentStage != Stage.Playing && CurrentStage != Stage.SensorLost) return;
            string text = Bridge.SensorWarning(Launch.Signals);
            if (text == null) return;
            float width = Screen.width * SensorWarningWidth;
            float height = small.CalcHeight(new GUIContent(text), width) + small.fontSize * 0.5f;
            var box = new Rect(Screen.width * SensorWarningLeft, Screen.height * SensorWarningHeight - height * 0.5f, width, height);
            DrawShade(box);
            OutlinedLabel(box, text, small);
        }

        // Где во время попытки стоит компактная подсказка: x, y и ширина (высота по тексту). По умолчанию сверху по центру;
        // игра может увести её в свободную часть экрана, чтобы не закрывать цель.
        protected virtual Rect TutorialHintArea
        {
            get { return new Rect(Screen.width * 0.14f, Screen.height * 0.17f, Screen.width * 0.72f, 0f); }
        }

        // Крупная надпись на тёмной полосе по всей ширине: читается на любой картинке и не лежит на шкалах.
        // centerHeight: доля высоты экрана, где центр надписи.
        protected void DrawNotice(string text, float centerHeight)
        {
            EnsureStyles();
            Rect band = DrawBand(centerHeight, big.fontSize * 1.5f);
            Label(Screen.width * 0.5f, band.center.y, text, big);
        }

        static Rect DrawBand(float centerHeight, float height)
        {
            var band = new Rect(0f, Screen.height * centerHeight - height * 0.5f, Screen.width, height);
            DrawShade(band);
            return band;
        }

        // Тёмная подложка под крупной надписью.
        static void DrawShade(Rect area)
        {
            GUI.color = new Color(0f, 0f, 0f, 0.72f);
            GUI.DrawTexture(area, Texture2D.whiteTexture);
            GUI.color = Color.white;
        }

        // Плашка пробы: тёмная полоса по высоте текста; предупреждение, остаток времени и подсказка волонтёру.
        void DrawTrialBanner()
        {
            string text = NeurotlonTexts.TrialText(trial.TimeLeft, trial.EndWaitLeft);
            float height = small.CalcHeight(new GUIContent(text), Screen.width * 0.9f) + small.fontSize * 0.7f;
            Rect band = DrawBand(TrialBannerHeight, height);
            Label(Screen.width * 0.5f, band.center.y, text, small);
        }

        // Заголовок шага: «Обучение: n из m», а у шага-проверки (его нельзя пропустить) «ПРОВЕРКА», чтобы тренировку и зачёт было видно.
        string TutorialTitle()
        {
            return tutorial.CanSkipNow ? NeurotlonTexts.TutorialCounter(tutorial.Index + 1, tutorial.Count) : NeurotlonTexts.TestTitle;
        }

        // Сначала новая подсказка крупно по центру на лёгком затемнении (ждёт Enter), потом компактная панель без затемнения.
        // Счётчик шагов, «Готово», при неудачах призыв волонтёра.
        void DrawTutorialBanner()
        {
            if (tutorial.Index >= tutorialTexts.Length) return;
            float scale = Mathf.Clamp(Screen.height / 1080f, 0.5f, 2.5f);
            float cx = Screen.width * 0.5f;
            if (tutorial.State == NeurotlonTutorial.Phase.Reading)
            {
                GUI.color = new Color(0f, 0f, 0f, 0.5f);
                GUI.DrawTexture(new Rect(0f, 0f, Screen.width, Screen.height), Texture2D.whiteTexture);
                GUI.color = Color.white;
                Label(cx, Screen.height * 0.30f, TutorialTitle(), medium);
                Label(cx, Screen.height * 0.5f, tutorialTexts[tutorial.Index], big);
                Label(cx, Screen.height * 0.70f, NeurotlonTexts.TutorialStart, medium);
                return;
            }
            bool done = tutorial.State == NeurotlonTutorial.Phase.Done;
            string text = done ? NeurotlonTexts.TutorialDone : tutorialTexts[tutorial.Index];
            Rect area = TutorialHintArea;
            float height = tutorialStyle.CalcHeight(new GUIContent(text), area.width);
            var box = new Rect(area.x, area.y, area.width, height + 16f * scale);
            GUI.color = new Color(0f, 0f, 0f, 0.62f);
            GUI.DrawTexture(box, Texture2D.whiteTexture);
            GUI.color = Color.white;
            Color keep = tutorialStyle.normal.textColor;
            tutorialStyle.normal.textColor = done ? new Color(0.55f, 0.95f, 0.55f) : Color.white;
            OutlinedLabel(new Rect(box.x, box.y + 8f * scale, box.width, height), text, tutorialStyle);
            tutorialStyle.normal.textColor = keep;
            string title = TutorialTitle();
            Vector2 size = medium.CalcSize(new GUIContent(title));
            var chip = new Rect(box.center.x - size.x * 0.5f - 20f * scale, box.y - 56f * scale, size.x + 40f * scale, 56f * scale);
            GUI.color = new Color(0f, 0f, 0f, 0.62f);
            GUI.DrawTexture(chip, Texture2D.whiteTexture);
            GUI.color = Color.white;
            Label(box.center.x, chip.center.y, title, medium);
            if (tutorial.NeedsHelp) DrawNotice(NeurotlonTexts.CallVolunteer, VolunteerCallHeight);
        }

        // Игра рисует таймер сама (в своей плашке), текст берёт из TimerText(); тогда кит свой таймер не рисует.
        protected virtual bool DrawsOwnTimer { get { return false; } }

        protected virtual string TimerText()
        {
            int seconds = Mathf.CeilToInt(TimeLeft);
            return (seconds / 60) + ":" + (seconds % 60).ToString("00");
        }

        // Надпись по центру (cx, cy): ширина 90 % экрана, высота по тексту, длинные фразы переносятся и не обрезаются.
        void Label(float cx, float cy, string text, GUIStyle style)
        {
            float width = Screen.width * 0.9f;
            float height = Mathf.Max(style.fontSize * 1.6f, style.CalcHeight(new GUIContent(text), width));
            OutlinedLabel(new Rect(cx - width / 2f, cy - height / 2f, width, height), text, style);
        }

        // Надпись с тёмной обводкой: читается на светлом и пёстром фоне. Цвет берётся из стиля.
        protected static void OutlinedLabel(Rect rect, string text, GUIStyle style)
        {
            Color fill = style.normal.textColor;
            float o = Mathf.Max(1.5f, style.fontSize / 18f);
            style.normal.textColor = new Color(0f, 0f, 0f, 0.92f * fill.a);       // обводка гаснет вместе с надписью
            for (int i = 0; i < 8; i++)
            {
                float a = i * Mathf.PI / 4f;
                GUI.Label(new Rect(rect.x + Mathf.Cos(a) * o, rect.y + Mathf.Sin(a) * o, rect.width, rect.height), text, style);
            }
            style.normal.textColor = fill;
            GUI.Label(rect, text, style);
        }

        void EnsureStyles()
        {
            if (big == null)
            {
                big = new GUIStyle(GUI.skin.label) { fontStyle = FontStyle.Bold, alignment = TextAnchor.MiddleCenter, wordWrap = true };
                medium = new GUIStyle(GUI.skin.label) { fontStyle = FontStyle.Bold, alignment = TextAnchor.MiddleCenter, wordWrap = true };
                small = new GUIStyle(GUI.skin.label) { fontStyle = FontStyle.Bold, alignment = TextAnchor.MiddleCenter, wordWrap = true };
                tutorialStyle = new GUIStyle(GUI.skin.label) { fontStyle = FontStyle.Bold, alignment = TextAnchor.MiddleCenter, wordWrap = true };
                big.normal.textColor = medium.normal.textColor = small.normal.textColor = tutorialStyle.normal.textColor = Color.white;
            }
            float scale = Mathf.Clamp(Screen.height / 1080f, 0.5f, 2.5f);          // размер шрифта следует за размером окна
            big.fontSize = Mathf.RoundToInt(72f * scale);
            medium.fontSize = Mathf.RoundToInt(40f * scale);
            small.fontSize = Mathf.RoundToInt(28f * scale);
            tutorialStyle.fontSize = Mathf.RoundToInt(40f * scale);
        }
    }
}
