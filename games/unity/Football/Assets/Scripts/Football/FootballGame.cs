using System.Collections.Generic;
using UnityEngine;

namespace Neurotlon.Games.Football
{
    // Футбол: змейка из конусов, потом удары по воротам с манекеном-вратарём. Камера всегда сзади мяча. Управление только
    // мышцами (ЭМГ): два датчика или запасной режим с одним. Запуск, мост, отсчёт, паузу и результат делает NeurotlonGame;
    // здесь правила (FootballRules), картинка, звук и экран игрока.
    public sealed class FootballGame : NeurotlonGame
    {
        enum Phase { Intro, Playing, Result }

        const float IntroSeconds = 1.8f;
        const float SandboxPhaseSeconds = 0.8f;     // в песочнице обучения заставка и итог элемента короткие
        const float ResultSeconds = 1.8f;
        const float RetryShowSeconds = 1.5f;
        const float CameraHeight = 1.6f;
        const float CameraBack = 2.6f;                    // отметка целиком выше нижней плашки
        const float CameraBackAimed = 2.5f;               // у ворот камера ближе к мячу: ворота крупнее, мяч выше нижней плашки
        const float CameraSmoothSeconds = 0.55f;
        const float RetryNoticeHeight = 0.22f;            // над подсказкой обучения, не на ней
        const float TrialPopupShift = 0.12f;              // в пробе надписи ниже плашки кита

        [Header("Объекты сцены")]
        [SerializeField] Transform ball;
        [SerializeField] Transform[] cones;
        [SerializeField] Camera viewCamera;
        [SerializeField] FootballSounds sounds;
        [SerializeField] FootballNet goalNet;           // сетка ворот (прогибается от мяча)
        [SerializeField] FootballKeeper keeper;         // манекен-вратарь

        static readonly Color Ink = new Color(0.02f, 0.03f, 0.07f, 0.92f);
        static readonly Color Cyan = new Color(0.25f, 0.92f, 1f, 1f);
        static readonly Color Good = new Color(0.15f, 1f, 0.40f, 1f);
        static readonly Color Okay = new Color(1f, 0.56f, 0.04f, 1f);
        static readonly Color Bad = new Color(0.95f, 0.35f, 0.35f, 1f);
        static readonly Color Idle = new Color(0.20f, 0.26f, 0.38f, 1f);
        static readonly Color PlaqueFill = new Color(0.03f, 0.06f, 0.13f, 0.90f);
        static readonly Color PlaqueEdge = new Color(0.30f, 0.88f, 1f, 1f);
        static readonly Color Cream = new Color(0.94f, 0.97f, 1f, 1f);

        readonly FootballTuning tuning = new FootballTuning();
        readonly int[] elementPoints = { -1, -1 };
        readonly int[] elementMax = { 0, 0 };
        FootballRules rules;
        SensorMode mode;
        string[] muscleSignals;
        IStrikeSource strikes;
        Phase phase;
        float phaseTimer;
        float resultTime;                                 // сколько показывается итог элемента
        string shotText;                                  // исход последнего удара элемента: крупно перед итогом
        bool shotGood;
        bool outro;                                       // игра окончена, картинка доигрывается
        GatesElement lastGates;                           // чей манекен на поле (ходит и после конца элемента)
        float keeperIdle;                                 // сколько он ходит после конца своего элемента
        Vector3 coast;                                    // скорость мяча после змейки
        FootballAimView aim;                              // стрелки предполагаемого пути мяча перед ударом
        readonly List<AimArrow> aimArrows = new List<AimArrow>();
        bool worldReady;                                  // сцена и физика мяча подготовлены (один раз: для обучения и для игры)
        bool tutorialActive;                              // идёт обучение: песочница на отдельных правилах, очки в результат не идут
        bool tutorialPlay;                                // идёт попытка шага: правила песочницы работают (пока читают подсказку, стоят)
        bool trialActive;                                 // идёт проба: свои правила по кругу
        FootballTutorial tutorial;                        // условия «шаг обучения засчитан»
        int tutorialProgress;                             // сколько частей шага уже сделано
        float retryTimer;                                 // показывается «Попробуйте ещё раз»: песочница стоит, потом заводится заново
        int debugScore = -1;                              // --debug-score N: показать этот счёт вместо настоящего (только подпись)
        FootballElement shown;                           // элемент, который сейчас показывается
        Muscles muscles;
        float lastForce;
        string popupText = "";
        bool popupGood;
        float popupTimer;
        FootballElement resultElement;
        int resultPoints, resultMax;

        // мяч и камера
        Vector3 ballPos;
        Vector3 lastBallPos;
        Vector3 camPos, camLook;
        bool camReady;
        Vector3 ballScale = Vector3.one;
        bool ballVisible = true;
        float ballScaleK = 1f;
        readonly List<SpentBall> spentBalls = new List<SpentBall>();
        Rigidbody ballProxy;                              // физическое тело мяча на змейке: толкает конусы по-настоящему
        SphereCollider ballProxyCollider;
        FootballCone[] coneBodies;                        // конусы-твёрдые тела: мяч даёт им импульс, дальше работает физика

        // Пробитый мяч живёт по физике: скорость берётся из удара, дальше гравитация, отскок от земли, качение с трением;
        // в сетке ворот мяч быстро гаснет. На следующий удар берётся новый мяч.
        sealed class SpentBall
        {
            public Transform body;
            public Vector3 pos, vel;
            public bool entered;                       // мяч влетел в ворота через проём
            public bool resting;
            public bool weak;                          // не докатился: лежит до следующего удара
            public int netMask;                         // с какими поверхностями сетки мяч сейчас в контакте (биты: задняя стенка, боковина, крыша)
            public float lastBumpTime = -1f;           // когда мяч в последний раз ударился о другой мяч (чтобы звук не стрекотал)
            public int contactId;
        }

        const float Gravity = 9.81f;
        int contactSeq;
        const float SpentBallRestitution = 0.6f;  // упругость удара мяча о мяч
        const float GroundBounce = 0.55f;         // доля вертикальной скорости, остающаяся после отскока от земли
        const float RollingDecel = 1.5f;          // торможение катящегося мяча, м/с²
        const float NetDrag = 1.6f;               // 1/с: сопротивление воздуха и нитей, основное торможение даёт пружина сетки
        const float NetStiffness = 650f;          // пружина сетки: мяч вдавливает её и отскакивает мягко
        const float NetDamping = 11f;
        const float NetMaxStretch = 0.30f;        // дальше этого сетка мяч не пропускает совсем
        const float KeeperBounce = 0.35f;         // доля скорости, с которой мяч отлетает от манекена
        const float KeeperLift = 0.4f;            // чуть вверх после удара о щит, м/с
        const float KeeperSoundSpeed = 0.6f;      // тише этого сближения щит не стучит
        float keeperOffset, keeperVelocity;

        GUIStyle nameStyle, scoreStyle, labelStyle, bigStyle, midStyle, popupStyle;

        // ---------- запуск ----------

        void Awake()
        {
            if (System.Array.IndexOf(System.Environment.GetCommandLineArgs(), "--fps") >= 0) gameObject.AddComponent<FootballFpsMeter>();
            int parsedScore;
            if (int.TryParse(ReadArg("--debug-score"), System.Globalization.NumberStyles.Integer, System.Globalization.CultureInfo.InvariantCulture, out parsedScore) && parsedScore >= 0)
                debugScore = parsedScore;
        }

        // Настройки из launch.json: правила, режим датчиков и источник удара (в режиме двух удар даёт рывок любого).
        protected override void OnLaunchLoaded()
        {
            tuning.Balls = Launch.FootballGoalBalls;
            tuning.MinForce = Launch.ReachForce;
            tuning.SnakeSeconds = tuning.GateSeconds = Launch.FootballElementLimitSeconds;
            muscleSignals = Launch.Signals;
            mode = SensorSetup.ModeFor(muscleSignals);
            strikes = new NeurotlonBridgeStrikeSource(Bridge, tuning.StrikeOnLevel, tuning.StrikeOffLevel, muscleSignals)
            {
                StrikeTimeoutSeconds = tuning.StrikeTimeoutSeconds,
            };
        }

        FootballRules NewRules(FootballTuning settings, KeeperMotion motion = null)
        {
            return new FootballRules(settings, Steering.Create(mode, settings), FootballRules.Order(ReadArg("--element")), motion);
        }

        // Зерно рывков манекена: своё на каждую сессию. Служебный параметр --keeper-seed N задаёт его для проверок и снимков.
        int KeeperSeed()
        {
            int seed;
            if (!int.TryParse(ReadArg("--keeper-seed"), System.Globalization.NumberStyles.Integer, System.Globalization.CultureInfo.InvariantCulture, out seed))
                seed = KeeperMotion.SeedFrom(Launch.SessionId);
            Debug.Log("Зерно рывков манекена: " + seed);
            return seed;
        }

        protected override bool ShowsSensorWarning { get { return true; } }

        protected override void OnGameStart()
        {
            PrepareWorld();
            var real = NewRules(tuning, new KeeperMotion(tuning, KeeperSeed()));
            real.MaxPoints = Launch.MaxPoints;
            StartRules(real);
        }

        // Сцена и физика мяча: один раз на запуск, и для обучения, и для игры.
        void PrepareWorld()
        {
            if (worldReady) return;
            worldReady = true;
            if (ball != null) ballScale = ball.localScale;
            if (cones != null)
            {
                coneBodies = new FootballCone[cones.Length];
                for (int i = 0; i < cones.Length; i++)
                    if (cones[i] != null) coneBodies[i] = cones[i].GetComponent<FootballCone>();
            }
            CreateBallProxy();
            aim = FootballAimView.Build(transform);
        }

        // После всех Update: на паузе и в отсчёте картинка не обновляется, а стрелки всё равно должны пропасть.
        void LateUpdate()
        {
            if (aim == null || rules == null) return;
            FootballAim.Plan(rules.Tuning, rules.Current, ControlAllowed, keeperOffset, aimArrows);
            aim.Show(aimArrows);
        }

        // Запустить правила (песочницы обучения, пробы или игры) с чистого листа: очки, надписи и физика прошлого прогона не переходят.
        void StartRules(FootballRules next)
        {
            rules = next;
            rules.Raised += OnRulesEvent;
            for (int i = 0; i < elementPoints.Length; i++) elementPoints[i] = -1;
            popupTimer = 0f;
            lastForce = 0f;
            lastGates = null;
            ShowCones(rules.Tuning.ConeY.Length);
            EnterIntro(rules.Current.Kind);
        }

        // ---------- обучение: все механики по очереди, каждая в своей песочнице ----------

        protected override string[] TutorialSteps()
        {
            tutorial = new FootballTutorial();
            var steps = FootballTutorial.Steps;
            var texts = new string[steps.Length];
            for (int i = 0; i < texts.Length; i++) texts[i] = FootballTutorial.TextFor(steps[i], mode);
            return texts;
        }

        // Переходы футбола: заставка и итог элемента, «Попробуйте ещё раз».
        protected override bool InGameTransition { get { return IsTransition(phase == Phase.Playing, retryTimer); } }

        public static bool IsTransition(bool elementRunning, float retryLeft)
        {
            return !elementRunning || retryLeft > 0f;
        }

        // Шаг начался (первый раз или повтор после неудачи за таймаут): песочница заводится заново и ждёт. Пока подсказку читают,
        // камера доезжает, сцена видна, а правила стоят.
        protected override void OnTutorialStepStart(int index)
        {
            BeginTutorialSandbox(FootballTutorial.Steps[index], false);
        }

        // Чтение закончилось или повтор: счётчики шага с нуля, правила пошли.
        protected override void OnTutorialTryStart(int index)
        {
            tutorial.Begin(FootballTutorial.Steps[index]);
            tutorialPlay = true;
        }

        // Песочница шага: короткие правила на копии настроек, мяч и конусы на местах. play: правила идут сразу (повтор)
        // или ждут начала попытки.
        void BeginTutorialSandbox(TutorialStep step, bool play)
        {
            PrepareWorld();
            tutorialActive = true;
            tutorialPlay = play;
            retryTimer = 0f;
            tutorial.Begin(step);
            tutorialProgress = tutorial.Progress;
            var sandbox = FootballTutorial.Sandbox(tuning, step);
            StartRules(new FootballRules(sandbox, Steering.Create(mode, sandbox), new[] { FootballTutorial.ElementOf(step) }));
        }

        protected override bool OnTutorialUpdate(int index, float dt)
        {
            if (!tutorialActive || rules == null) return false;
            if (retryTimer > 0f)
            {
                // попытка провалена: песочница стоит, видна подпись; потом начинается заново, без ожидания таймаута
                retryTimer -= dt;
                if (retryTimer <= 0f) BeginTutorialSandbox(tutorial.Step, true);
                else UpdateVisuals(dt);
                return false;
            }
            StepGame(dt);
            if (!tutorialPlay) return false;
            var snake = rules.Current as SnakeElement;
            if (snake != null && phase == Phase.Playing) tutorial.ObserveBall(snake.X);
            if (tutorial.Progress > tutorialProgress)
            {
                tutorialProgress = tutorial.Progress;
                NoteTutorialProgress();                  // часть шага сделана: волонтёр пока не нужен, время попытки заново
            }
            if (tutorial.Retry)
            {
                retryTimer = RetryShowSeconds;
                return false;
            }
            return tutorial.Done;
        }

        // Обучение закончилось: песочницу убрать.
        protected override void OnTutorialEnd()
        {
            tutorialActive = false;
            tutorialPlay = false;
            retryTimer = 0f;
            ClearSpent();
        }

        // Подсказка обучения стоит слева (там свободно), чтобы не закрывать ворота и мяч.
        protected override Rect TutorialHintArea
        {
            get { return new Rect(Screen.width * 0.01f, Screen.height * 0.34f, Screen.width * 0.37f, 0f); }
        }

        // вверху: внизу мяч и конус
        protected override float VolunteerCallHeight { get { return 0.11f; } }

        protected override void DrawTutorial(int index)
        {
            float s = Screen.height / 1080f;
            EnsureStyles(s);
            DrawBottom(s);
            if (retryTimer > 0f) DrawNotice(NeurotlonTexts.TutorialRepeat, RetryNoticeHeight);
            else if (popupTimer > 0f) DrawShotPopup(s);           // «Манекен отбил», «Мяч не докатился»: видно, что удар был
            if (tutorial.Step == TutorialStep.Steer) DrawSteerMarks(s);
        }

        // Какие стороны на шаге руления уже получились.
        void DrawSteerMarks(float s)
        {
            float w = Screen.width, y = Screen.height - 20f * s - 112f * s - 64f * s;
            midStyle.alignment = TextAnchor.MiddleCenter;
            Color keep = midStyle.normal.textColor;
            midStyle.normal.textColor = tutorial.WentLeft ? Good : Cream;
            OutlinedLabel(new Rect(w * 0.30f, y, w * 0.18f, 48f * s), tutorial.WentLeft ? "ВЛЕВО: ГОТОВО" : "ВЛЕВО", midStyle);
            midStyle.normal.textColor = tutorial.WentRight ? Good : Cream;
            OutlinedLabel(new Rect(w * 0.52f, y, w * 0.18f, 48f * s), tutorial.WentRight ? "ВПРАВО: ГОТОВО" : "ВПРАВО", midStyle);
            midStyle.normal.textColor = keep;
        }

        // ---------- проба: змейка и ворота по кругу, очки не идут ----------

        protected override void OnTrialStart()
        {
            PrepareWorld();
            trialActive = true;
            StartRules(NewRules(tuning));
        }

        protected override void OnTrialUpdate(float dt)
        {
            StepGame(dt);
        }

        protected override void DrawTrial()
        {
            DrawGame();
        }

        protected override void OnTrialEnd()
        {
            trialActive = false;
            ClearSpent();
        }

        protected override float TrialBannerHeight { get { return 0.22f; } }

        // ---------- ход игры ----------

        protected override void OnGameUpdate(float dt)
        {
            StepGame(dt);
        }

        // Ход игры, пробы или песочницы обучения: сигналы, фазы (заставка, игра, итог элемента), картинка.
        void StepGame(float dt)
        {
            muscles = new Muscles(Bridge.Value(muscleSignals[0]), muscleSignals.Length > 1 ? Bridge.Value(muscleSignals[1]) : null);
            bool running = ControlAllowed;          // карточка шага, «Готово», переходы: правила стоят, рывки выбрасываются
            float? strike = strikes.Poll(dt, running && rules.Current.ReadyForStrike);
            phaseTimer -= dt;
            popupTimer -= dt;
            switch (phase)
            {
                case Phase.Intro:
                    if (phaseTimer <= 0f) phase = Phase.Playing;
                    break;
                case Phase.Playing:
                    if (running) rules.Step(dt, muscles, strike);
                    break;
                case Phase.Result:
                    resultTime += dt;
                    if (phaseTimer > 0f) break;
                    if (!rules.Over) EnterIntro(rules.Current.Kind);
                    else if (tutorialActive) tutorial.MarkRetry();            // песочница кончилась, а механика не сработала
                    else if (trialActive) StartRules(NewRules(tuning));
                    break;
            }
            UpdateVisuals(dt);
            if (rules.Over && !Practice) FinishGame();             // результат пишется сразу, картинка доигрывается
        }

        // ---------- завершение: мяч долетает и успокаивается, манекен ходит, исход и итог крупно ----------

        protected override float OutroSeconds { get { return tuning.OutroSeconds; } }

        protected override void OnFinishedUpdate(float dt)
        {
            if (rules == null) return;
            if (!outro) BeginOutro();
            resultTime += dt;
            popupTimer -= dt;
            UpdateVisuals(dt);
        }

        // Конец по элементам уже показывает итог; конец по времени — посреди элемента: его тоже доиграть и подвести.
        void BeginOutro()
        {
            outro = true;
            if (phase == Phase.Result) return;
            var gates = rules.Current as GatesElement;
            if (gates != null) LetFlyingBallGo(gates);
            ShowResult(rules.Current.Kind, rules.Current.Points);
        }

        void ShowResult(FootballElement element, int points)
        {
            resultElement = element;
            resultPoints = points;
            resultMax = rules.Current.MaxPoints;
            elementPoints[(int)element] = points;
            elementMax[(int)element] = resultMax;
            shown = element;
            phase = Phase.Result;
            resultTime = 0f;
            bool gates = element == FootballElement.Gates;
            phaseTimer = tutorialActive ? SandboxPhaseSeconds : (gates ? tuning.OutroSeconds : ResultSeconds);
        }

        // Элемент кончился, пока мяч летел: он не исчезает, а летит дальше по физике (гол уже не засчитывается).
        void LetFlyingBallGo(GatesElement gates)
        {
            if (ball == null || gates.Phase != GatesElement.PhaseKind.Flying) return;
            Shot shot = gates.LastShot;
            Vector3 at = FlightPoint(shot, gates.FlightProgress);
            AddSpent(at, new Vector3(shot.Speed * 0.85f, 0f, 0f), false);
        }

        protected override IList<ResultEntryData> BuildResult()
        {
            return new List<ResultEntryData> { rules.ResultFor(Launch.Participants[0].code) };
        }

        protected override bool DrawsOwnTimer { get { return true; } }

        protected override string TimerText()
        {
            int seconds = Mathf.CeilToInt(rules != null ? rules.ElementTimeLeft(TimeLeft) : TimeLeft);
            return (seconds / 60) + ":" + (seconds % 60).ToString("00");
        }

        protected override string FinishedMessage()
        {
            if (rules == null) return base.FinishedMessage();
            return "Конусы: " + rules.SnakePoints + "\nГолы: " + rules.GatePoints + "\nВсего очков: " + rules.Score;
        }

        // ---------- события правил ----------

        void OnRulesEvent(FootballEvent e)
        {
            if (tutorialActive) tutorial.ObserveEvent(e);
            if (sounds != null) sounds.Play(e);
            var gates = rules.Current as GatesElement;
            switch (e.Kind)
            {
                case FootballEventKind.Kick:
                    RemoveWeakBalls();                  // недокатившиеся не копятся на пути следующего мяча
                    if (gates != null) lastForce = gates.LastShot.Force;
                    break;
                case FootballEventKind.Goal:
                    ShowPopup("Гол!", true);
                    SetShot("ГОЛ!", true);
                    if (gates != null) SpawnSpent(gates);
                    break;
                case FootballEventKind.Saved:
                    ShowPopup("Манекен отбил", false);
                    SetShot("МАНЕКЕН ОТБИЛ", false);
                    if (gates != null) SpawnSpent(gates);
                    break;
                case FootballEventKind.Short:
                    ShowPopup("Не докатился: сильнее", false);
                    SetShot("МЯЧ НЕ ДОКАТИЛСЯ", false);
                    if (gates != null) SpawnSpent(gates);
                    break;
                case FootballEventKind.ElementFinished:
                    if (gates != null) LetFlyingBallGo(gates);
                    ShowResult(e.Element, e.Points);
                    break;
            }
        }

        void SetShot(string text, bool good)
        {
            shotText = text;
            shotGood = good;
        }

        void ShowPopup(string text, bool good)
        {
            popupText = text;
            popupGood = good;
            popupTimer = 1.4f;
        }

        void EnterIntro(FootballElement kind)
        {
            ClearSpent();
            shotText = null;
            if (kind == FootballElement.Snake) ResetCones();
            shown = kind;
            phase = Phase.Intro;
            phaseTimer = tutorialActive ? SandboxPhaseSeconds : IntroSeconds;
            ballPos = StartPosition(kind);
            lastBallPos = ballPos;
            if (ball != null) ball.position = ballPos;
            if (!camReady)
            {
                var pose = CameraPose(kind);
                camPos = pose.pos;
                camLook = pose.look;
                camReady = true;
            }
        }

        // ---------- положения ----------

        static Vector3 StartPosition(FootballElement kind)
        {
            Vector3 p = kind == FootballElement.Gates ? FootballLayout.GateBall : FootballLayout.SnakeBall;
            p.y = FootballLayout.BallRadius;
            return p;
        }

        struct Pose { public Vector3 pos, look; }

        Pose CameraPose(FootballElement kind)
        {
            Vector3 start = StartPosition(kind);
            var pose = new Pose();
            if (kind == FootballElement.Gates)
            {
                pose.pos = new Vector3(start.x - CameraBackAimed, CameraHeight, start.z);
                pose.look = new Vector3(FootballLayout.GoalMouth.x, 0.25f, FootballLayout.GoalMouth.z);
                return pose;
            }
            Vector3 at = phase == Phase.Intro ? start : ballPos;                 // змейка: камера едет за мячом
            pose.pos = new Vector3(at.x * 0.35f, CameraHeight, at.z - CameraBack);
            pose.look = new Vector3(at.x * 0.6f, 0.15f, at.z + 3.2f);
            return pose;
        }

        // ---------- картинка ----------

        void UpdateVisuals(float dt)
        {
            if (rules == null || ball == null) return;
            var current = rules.Current as GatesElement;
            if (current != null) lastGates = current;
            ballVisible = true;
            ballScaleK = 1f;
            FootballElement kind = phase == Phase.Result ? shown : rules.Current.Kind;
            if (phase != Phase.Intro) shown = kind;
            if (kind == FootballElement.Snake) VisualsSnake(dt);
            else VisualsGates();
            VisualsKeeper(dt);
            Roll();
            ball.position = ballPos;
            ball.localScale = ballScale * ballScaleK;
            if (ball.gameObject.activeSelf != ballVisible) ball.gameObject.SetActive(ballVisible);
            UpdateSpent(dt);
            SyncBallProxy();
            UpdateCamera(dt);
        }

        void VisualsSnake(float dt)
        {
            if (phase == Phase.Intro) { ballPos = StartPosition(FootballElement.Snake); return; }
            if (phase == Phase.Result)
            {
                ballPos += coast * dt;                                           // мяч докатывается, камера едет за ним
                coast *= Mathf.Exp(-tuning.CoastDecay * dt);
                return;
            }
            var s = rules.Current as SnakeElement;
            if (s == null) return;
            var next = new Vector3(s.X, FootballLayout.BallRadius, s.Y);
            if (dt > 0f) coast = Vector3.ClampMagnitude((next - ballPos) / dt, 2f * tuning.ForwardSpeed);
            ballPos = next;
        }

        void VisualsGates()
        {
            Vector3 start = StartPosition(FootballElement.Gates);
            if (phase == Phase.Intro) { ballPos = start; return; }
            if (phase == Phase.Result)
            {
                // пробитый мяч уже живёт копией; не пробитый (кончилось время) остаётся на отметке
                ballVisible = lastGates == null || lastGates.Phase == GatesElement.PhaseKind.Aiming;
                ballPos = start;
                return;
            }
            var g = rules.Current as GatesElement;
            if (g == null) return;
            ballPos = g.Phase == GatesElement.PhaseKind.Flying ? FlightPoint(g.LastShot, g.FlightProgress) : start;
            if (g.Phase != GatesElement.PhaseKind.Settling) return;
            // пробитый мяч лежит копией; в конце паузы на отметке вырастает новый
            lastBallPos = ballPos;
            ballVisible = g.SettleProgress >= 0.45f;
            ballScaleK = Mathf.SmoothStep(0.25f, 1f, Mathf.Clamp01((g.SettleProgress - 0.45f) / 0.35f));
        }

        // Где мяч на доле progress полёта: прямо к середине ворот, низкой дугой; слабый удар катится и встаёт.
        Vector3 FlightPoint(Shot shot, float progress)
        {
            bool rolling = shot.Outcome == ShotOutcome.Short;
            float travelled = shot.Distance * (rolling ? 1f - (1f - progress) * (1f - progress) : progress);
            float lift = shot.HeightAt(rules.Tuning, travelled) - rules.Tuning.BallRadius;
            return FootballAim.Point(travelled, FootballLayout.BallRadius + lift);
        }

        void VisualsKeeper(float dt)
        {
            if (keeper == null) return;
            if (keeper.gameObject.activeSelf != rules.Tuning.KeeperEnabled) keeper.gameObject.SetActive(rules.Tuning.KeeperEnabled);
            float offset = 0f;
            float maxSpeed = 0f;
            if (lastGates != null)
            {
                bool walking = !lastGates.Finished && !outro;
                keeperIdle = walking ? 0f : keeperIdle + dt;
                offset = lastGates.Keeper.OffsetAt(lastGates.Clock + keeperIdle);
                maxSpeed = lastGates.Keeper.MaxSpeed;
            }
            keeperVelocity = dt > 0f ? Mathf.Clamp((offset - keeperOffset) / dt, -maxSpeed, maxSpeed) : 0f;
            keeperOffset = offset;
            keeper.SetOffset(offset);
        }

        // Щит манекена твёрдый и для лежащих, отскакивающих и выкатывающихся из ворот мячей: идущий манекен толкает их.
        void HitKeeper(SpentBall sb)
        {
            if (keeper == null || !keeper.gameObject.activeSelf) return;
            float into;
            if (!KeeperCollision.Resolve(rules.Tuning, keeperOffset, keeperVelocity, KeeperBounce, ref sb.pos, ref sb.vel, out into)) return;
            if (into <= 0f) return;
            sb.resting = false;
            if (into > KeeperSoundSpeed && Time.time - sb.lastBumpTime > 0.2f && sounds != null)
            {
                sounds.Impact(FootballSurface.Keeper, into);
                sb.lastBumpTime = Time.time;
            }
        }

        // Физическое тело мяча (кинематическое): идёт по траектории игры и толкает конусы, на которые наталкивается.
        // Включено только пока идёт змейка; на воротах мяч конусов не касается.
        void CreateBallProxy()
        {
            var go = new GameObject("МячФизика");
            go.transform.SetParent(transform, false);
            ballProxy = go.AddComponent<Rigidbody>();
            ballProxy.isKinematic = true;
            ballProxy.interpolation = RigidbodyInterpolation.Interpolate;
            ballProxyCollider = go.AddComponent<SphereCollider>();
            ballProxyCollider.radius = FootballLayout.BallRadius;
            ballProxyCollider.sharedMaterial = FootballCone.MakeMaterial("BallPhysics", 0.4f, FootballCone.BallBounciness);
            Physics.bounceThreshold = FootballCone.BounceThreshold;
            ballProxyCollider.enabled = false;
        }

        void SyncBallProxy()
        {
            if (ballProxy == null || rules == null) return;
            bool solid = phase == Phase.Playing && rules.Current is SnakeElement;
            if (ballProxyCollider.enabled != solid)
            {
                ballProxyCollider.enabled = solid;
                ballProxy.position = ballPos;                 // включается на месте мяча: без «проезда» по полю
                ballProxy.rotation = Quaternion.identity;
                return;
            }
            if (solid) ballProxy.MovePosition(ballPos);
        }

        // Выставить первые count конусов (в песочницах обучения не все) на исходные места.
        void ShowCones(int count)
        {
            if (cones == null) return;
            for (int i = 0; i < cones.Length; i++)
                if (cones[i] != null) cones[i].gameObject.SetActive(i < count);
            ResetCones();
        }

        void ResetCones()
        {
            if (coneBodies == null) return;
            foreach (var cone in coneBodies)
                if (cone != null && cone.gameObject.activeSelf) cone.ResetPose();
        }

        // Мяч после удара дальше живёт по физике: летит в сетку, отскакивает от манекена или лежит там, куда докатился.
        void SpawnSpent(GatesElement gates)
        {
            if (ball == null) return;
            Shot shot = gates.LastShot;
            Vector3 at = FlightPoint(shot, 1f);
            Vector3 v = Vector3.zero;
            if (shot.Outcome == ShotOutcome.Goal) v = new Vector3(shot.Speed * 0.85f, 0.4f, 0f);
            else if (shot.Outcome == ShotOutcome.Saved)
            {
                // отскок по месту касания: от плоскости щита назад, от края фигуры в сторону
                float into;
                v = KeeperCollision.Bounce(new Vector3(shot.Speed, 0f, 0f), KeeperCollision.Normal(shot.Contact), keeperVelocity, KeeperBounce, out into)
                    + Vector3.up * KeeperLift;
                if (sounds != null) sounds.Impact(FootballSurface.Keeper, shot.Speed);
            }
            AddSpent(at, v, shot.Outcome == ShotOutcome.Short);
        }

        void RemoveWeakBalls()
        {
            for (int i = spentBalls.Count - 1; i >= 0; i--)
            {
                if (!spentBalls[i].weak) continue;
                ReleaseContacts(spentBalls[i]);
                if (spentBalls[i].body != null) Destroy(spentBalls[i].body.gameObject);
                spentBalls.RemoveAt(i);
            }
        }

        // Копия мяча, которая дальше живёт по физике.
        void AddSpent(Vector3 at, Vector3 v, bool resting)
        {
            var body = Instantiate(ball.gameObject).transform;
            body.name = "ПробитыйМяч";
            body.localScale = ballScale;
            body.position = at;
            body.rotation = ball.rotation;
            body.gameObject.SetActive(true);
            spentBalls.Add(new SpentBall { body = body, pos = at, vel = v, resting = resting, weak = resting, contactId = ++contactSeq });
        }

        void UpdateSpent(float dt)
        {
            const float step = 1f / 120f;
            float left = Mathf.Min(dt, 0.1f);
            while (left > 0f)
            {
                float h = Mathf.Min(step, left);
                left -= h;
                foreach (var sb in spentBalls) if (!sb.resting) StepSpent(sb, h);
                foreach (var sb in spentBalls) HitKeeper(sb);
                CollideSpent();
            }
            foreach (var sb in spentBalls) sb.body.position = sb.pos;
        }

        // Мячи на поле сталкиваются между собой: новый мяч толкает лежащие, а те катятся.
        void CollideSpent()
        {
            float r = FootballLayout.BallRadius;
            for (int i = 0; i < spentBalls.Count; i++)
            {
                for (int j = i + 1; j < spentBalls.Count; j++)
                {
                    var a = spentBalls[i];
                    var b = spentBalls[j];
                    if (a.resting && b.resting) continue;
                    float impact;
                    if (BallCollisions.Resolve(ref a.pos, ref a.vel, ref b.pos, ref b.vel, r, SpentBallRestitution, out impact))
                    {
                        if (impact > 0.4f && Time.time - Mathf.Max(a.lastBumpTime, b.lastBumpTime) > 0.12f && sounds != null)
                        {
                            sounds.Impact(FootballSurface.Ball, impact * 1.5f);                // мяч о мяч — тот же глухой удар, что мяч о землю
                            a.lastBumpTime = b.lastBumpTime = Time.time;
                        }
                        if (a.vel.sqrMagnitude > 1e-4f) a.resting = false;
                        if (b.vel.sqrMagnitude > 1e-4f) b.resting = false;
                    }
                }
            }
        }

        // Сетка ворот как пружина: мяч, влетевший внутрь, давит на наклонную заднюю стенку, боковины и крышу;
        // сетка прогибается наружу (FootballNet), а мяч мягко останавливается и отскакивает.
        void NetContact(SpentBall sb, float front, Vector3 g, float r, float dt)
        {
            float height = tuning.GoalHeight;
            var wallBottom = new Vector2(front + tuning.GoalDepthBottom, 0f);
            var wallTop = new Vector2(front + tuning.GoalDepthTop, height);
            Vector2 along = (wallTop - wallBottom).normalized;
            var outward = new Vector2(along.y, -along.x);                                   // наружу от внутренности ворот: назад и вверх
            float back = Vector2.Dot(new Vector2(sb.pos.x, sb.pos.y) - wallBottom, outward) + r;
            float lateral = sb.pos.z - g.z;
            float sidePenetration = Mathf.Abs(lateral) + r - tuning.GoalHalfWidth;
            float roof = sb.pos.x < front + tuning.GoalDepthTop + r ? sb.pos.y + r - height : -1f;
            NetSurface(sb, 0, back, new Vector3(outward.x, outward.y, 0f), dt);
            NetSurface(sb, 1, sidePenetration, new Vector3(0f, 0f, lateral >= 0f ? 1f : -1f), dt);
            NetSurface(sb, 2, roof, Vector3.up, dt);
        }

        void NetSurface(SpentBall sb, int surface, float penetration, Vector3 normal, float dt)
        {
            int id = sb.contactId * 4 + surface;
            int bit = 1 << surface;
            if (penetration > 0f)
            {
                float outwardSpeed = Mathf.Max(0f, Vector3.Dot(sb.vel, normal));
                sb.vel -= normal * ((NetStiffness * penetration + NetDamping * outwardSpeed) * dt);
                sb.netMask |= bit;
                if (goalNet != null) goalNet.Press(id, sb.pos, Mathf.Min(penetration, NetMaxStretch), normal);
            }
            else if ((sb.netMask & bit) != 0)
            {
                sb.netMask &= ~bit;
                if (goalNet != null) goalNet.Release(id);
            }
        }

        void StepSpent(SpentBall sb, float dt)
        {
            float r = FootballLayout.BallRadius;
            Vector3 before = sb.pos;
            sb.vel.y -= Gravity * dt;
            sb.pos += sb.vel * dt;
            // сетка ворот: внутрь мяч попадает только через проём (под перекладиной); сверху и сзади садится на сетку
            var g = FootballLayout.GoalMouth;
            float front = g.x - 0.014f, side = tuning.GoalHalfWidth - r;
            float lateral = Mathf.Abs(sb.pos.z - g.z);
            if (!sb.entered && before.x <= front && sb.pos.x > front && lateral < side && sb.pos.y < tuning.GoalHeight - r * 0.5f)
            {
                sb.entered = true;
                if (sounds != null) sounds.Impact(FootballSurface.Net, sb.vel.magnitude);
            }
            if (sb.entered)
            {
                float k = Mathf.Exp(-NetDrag * dt);
                sb.vel.x *= k;
                sb.vel.z *= k;
                NetContact(sb, front, g, r, dt);
                // жёсткие границы на случай очень сильного удара: сетка растягивается не дальше NetMaxStretch
                float limit = front + tuning.NetBackDepth(sb.pos.y) + NetMaxStretch - r * 0.8f;
                if (sb.pos.x > limit) { sb.pos.x = limit; sb.vel.x = -Mathf.Abs(sb.vel.x) * 0.1f; }
                float sideLimit = side + NetMaxStretch;
                if (lateral > sideLimit) { sb.pos.z = g.z + Mathf.Sign(sb.pos.z - g.z) * sideLimit; sb.vel.z = -sb.vel.z * 0.1f; }
                float ceiling = tuning.GoalHeight - r + NetMaxStretch;
                if (sb.pos.y > ceiling) { sb.pos.y = ceiling; sb.vel.y = Mathf.Min(sb.vel.y, 0f); }
            }
            else if (lateral < tuning.GoalHalfWidth + r)
            {
                // мяч снаружи: над воротами он падает на крышу сетки или на её наклонную заднюю стенку и скатывается
                float top = tuning.NetTopHeight(sb.pos.x - front);
                float topBefore = tuning.NetTopHeight(before.x - front);
                if (top > 0f && sb.pos.y < top + r && before.y >= Mathf.Max(top, topBefore) + r - 0.03f)
                {
                    sb.pos.y = top + r;
                    if (sb.vel.y < 0f) sb.vel.y = -sb.vel.y * 0.12f;
                    sb.vel.x *= 0.94f;
                    if (sb.pos.x - front > tuning.GoalDepthTop) sb.vel.x += Gravity * 0.5f * dt;     // по наклонной стенке мяч съезжает назад
                }
            }
            // земля
            if (sb.pos.y <= r)
            {
                sb.pos.y = r;
                if (sb.vel.y < -0.7f)
                {
                    if (sounds != null) sounds.Impact(FootballSurface.Ground, -sb.vel.y * 1.5f);
                    sb.vel.y = -sb.vel.y * GroundBounce;
                    sb.vel.x *= 0.9f;
                    sb.vel.z *= 0.9f;
                }
                else
                {
                    sb.vel.y = 0f;
                    float speed = new Vector2(sb.vel.x, sb.vel.z).magnitude;
                    float slowed = Mathf.Max(0f, speed - RollingDecel * dt);
                    if (speed > 1e-4f) { float f = slowed / speed; sb.vel.x *= f; sb.vel.z *= f; }
                    if (slowed < 0.03f) { sb.vel = Vector3.zero; sb.resting = true; }
                }
            }
            // граница поля: за бортами мяч не катится
            float limitX = FootballLayout.FieldWidth * 0.5f - 0.5f, limitZ = FootballLayout.FieldDepth * 0.5f - 0.2f;
            sb.pos.x = Mathf.Clamp(sb.pos.x, -limitX, limitX);
            sb.pos.z = Mathf.Clamp(sb.pos.z, -limitZ, limitZ);
            // вращение по пройденному пути
            Vector3 d = sb.pos - before;
            d.y = 0f;
            if (d.sqrMagnitude > 1e-10f)
            {
                Vector3 axis = Vector3.Cross(Vector3.up, d.normalized);
                sb.body.Rotate(axis, d.magnitude / r * Mathf.Rad2Deg, Space.World);
            }
        }

        void ClearSpent()
        {
            foreach (var sb in spentBalls) ReleaseContacts(sb);
            foreach (var sb in spentBalls) if (sb.body != null) Destroy(sb.body.gameObject);
            spentBalls.Clear();
        }

        // Убираемый мяч мог давить на сетку ворот: отпустить её, иначе прогиб останется.
        void ReleaseContacts(SpentBall sb)
        {
            if (goalNet == null) return;
            for (int surface = 0; surface < 3; surface++) goalNet.Release(sb.contactId * 4 + surface);
        }

        void Roll()
        {
            Vector3 d = ballPos - lastBallPos;
            d.y = 0f;
            if (d.sqrMagnitude > 1e-8f)
            {
                Vector3 axis = Vector3.Cross(Vector3.up, d.normalized);
                ball.Rotate(axis, d.magnitude / FootballLayout.BallRadius * Mathf.Rad2Deg, Space.World);
            }
            lastBallPos = ballPos;
        }

        void UpdateCamera(float dt)
        {
            if (viewCamera == null) return;
            var pose = CameraPose(shown);
            float k = 1f - Mathf.Exp(-dt / CameraSmoothSeconds);
            camPos = Vector3.Lerp(camPos, pose.pos, k);
            camLook = Vector3.Lerp(camLook, pose.look, k);
            viewCamera.transform.position = camPos;
            viewCamera.transform.rotation = Quaternion.LookRotation(camLook - camPos, Vector3.up);
        }

        // ---------- экран игрока ----------

        bool Practice { get { return tutorialActive || trialActive; } }

        protected override void DrawGame()
        {
            float s = Screen.height / 1080f;
            float w = Screen.width;
            EnsureStyles(s);
            float plaqueW = Mathf.Min(w * 0.94f, 1180f * s);
            float px = (w - plaqueW) * 0.5f;

            var top = new Rect(px, 20f * s, plaqueW, 88f * s);
            Plaque(top, s);
            DrawName(top, s);
            DrawElementPips(top, s);
            if (!Practice && phase != Phase.Result)               // на итоге элемента не показывать время следующего
            {
                scoreStyle.alignment = TextAnchor.MiddleLeft;
                OutlinedLabel(FootballHud.TimerRect(top, s), TimerText(), scoreStyle);
            }
            scoreStyle.alignment = TextAnchor.MiddleRight;
            int score = debugScore >= 0 ? debugScore : (rules != null ? rules.Score : 0);          // --debug-score меняет только подпись, в результат не идёт
            // в пробе очки не идут в результат: вместо счёта подпись
            string scoreText = Practice ? NoScoreLabel : NeurotlonHud.ScoreText(score);
            Rect scoreRect = NeurotlonHud.RightAligned(FootballHud.ScoreRightEdge(top, s), top.y, top.height, scoreText, scoreStyle.fontSize, top.width * 0.2f);
            OutlinedLabel(scoreRect, scoreText, scoreStyle);

            DrawBottom(s);
            DrawTries(top, s);
            if (phase == Phase.Intro) DrawIntro(s);
            else if (phase == Phase.Result && shotText != null && resultTime < tuning.OutroShotSeconds) DrawFinalShot(s);
            else if (phase == Phase.Result) DrawResultPopup(s);                 // надпись удара в итоге не нужна: наложилась бы на итог
            else if (popupTimer > 0f) DrawShotPopup(s);
        }

        // Имя в одну строку слева от плиток элементов: длинное уменьшается, а не рвётся посреди слова.
        void DrawName(Rect top, float s)
        {
            string name = PlayerName();
            float room = top.width * 0.5f - 100f * s;
            nameStyle.alignment = TextAnchor.MiddleLeft;
            NeurotlonHud.SingleLine(nameStyle);
            nameStyle.fontSize = FootballHud.FittedFontSize(nameStyle.fontSize, nameStyle.CalcSize(new GUIContent(name)).x, room);
            OutlinedLabel(new Rect(top.x + 36f * s, top.y, room, top.height), name, nameStyle);
        }

        void DrawIntro(float s)
        {
            float w = Screen.width, h = Screen.height;
            GUI.color = new Color(0f, 0f, 0f, 0.55f);
            GUI.DrawTexture(new Rect(0f, h * 0.30f, w, h * 0.30f), Texture2D.whiteTexture);
            GUI.color = Color.white;
            bigStyle.alignment = TextAnchor.MiddleCenter;
            midStyle.alignment = TextAnchor.MiddleCenter;
            OutlinedLabel(new Rect(0f, h * 0.32f, w, 50f * s), "ЗАДАНИЕ " + (rules.CurrentIndex + 1) + " ИЗ " + elementPoints.Length, midStyle);
            OutlinedLabel(new Rect(0f, h * 0.38f, w, 100f * s), IntroTitle(shown), bigStyle);
        }

        // Под верхней плашкой: кружки конусов змейки или мячей ворот (зелёный: балл, красный: нет, рамка: следующий).
        void DrawTries(Rect top, float s)
        {
            if (rules == null || rules.Over || phase != Phase.Playing) return;
            var snake = rules.Current as SnakeElement;
            var gates = rules.Current as GatesElement;
            int count = rules.Current.MaxPoints;
            float size = 30f * s, gap = 14f * s;
            float total = count * size + (count - 1) * gap;
            float x0 = top.x + (top.width - total) * 0.5f, y0 = top.yMax + 10f * s;
            bool currentMarked = false;
            for (int i = 0; i < count; i++)
            {
                Color c = Idle;
                if (snake != null)
                {
                    var mark = snake.MarkOf(i);
                    if (mark != ConeMark.Pending) c = mark == ConeMark.Scored ? Good : Bad;
                }
                else
                {
                    var outcome = gates.OutcomeOf(i);
                    if (outcome.HasValue) c = outcome.Value == ShotOutcome.Goal ? Good : Bad;
                }
                bool current = !currentMarked && c == Idle;
                currentMarked |= current;
                Pip(new Rect(x0 + i * (size + gap), y0, size, size), c, current, 3f);
            }
        }

        static void Pip(Rect area, Color fill, bool current, float border)
        {
            GUI.color = current ? Cyan : Ink;
            GUI.DrawTexture(new Rect(area.x - border, area.y - border, area.width + 2f * border, area.height + 2f * border), Texture2D.whiteTexture);
            GUI.color = fill;
            GUI.DrawTexture(area, Texture2D.whiteTexture);
            GUI.color = Color.white;
        }

        void DrawShotPopup(float s)
        {
            float w = Screen.width, h = Screen.height;
            popupStyle.alignment = TextAnchor.MiddleCenter;
            int old = popupStyle.fontSize;
            popupStyle.fontSize = Mathf.RoundToInt(92f * s);
            popupStyle.normal.textColor = popupGood ? Good : Bad;
            float shift = trialActive ? TrialPopupShift : 0f;
            OutcomeLabel(new Rect(0f, h * (0.24f + shift) - 60f * s, w, 120f * s), popupText);                 // под плашкой и у верха ворот
            popupStyle.fontSize = old;
        }

        // Исход последнего удара элемента крупно, перед итогом.
        void DrawFinalShot(float s)
        {
            float w = Screen.width, h = Screen.height;
            popupStyle.alignment = TextAnchor.MiddleCenter;
            popupStyle.normal.textColor = shotGood ? Good : Bad;
            int old = popupStyle.fontSize;
            popupStyle.fontSize = Mathf.RoundToInt((shotGood ? 150f : 96f) * s);
            float shift = trialActive ? TrialPopupShift : 0f;
            OutcomeLabel(new Rect(0f, h * (0.17f + shift), w, 180f * s), shotText);
            popupStyle.fontSize = old;
        }

        void DrawResultPopup(float s)
        {
            float w = Screen.width, h = Screen.height;
            popupStyle.alignment = TextAnchor.MiddleCenter;
            popupStyle.normal.textColor = PointsColor(resultPoints, resultMax);
            float shift = trialActive ? TrialPopupShift : 0f;
            // в верхней части экрана, под плашкой игрока: ниже летает мяч, надпись его не закрывает
            OutcomeLabel(new Rect(0f, h * (0.19f + shift), w, 150f * s), ResultText(resultElement, resultPoints, resultMax));
        }

        // Исход на тёмной подложке по ширине надписи: читается и на трибунах, и на светлых щитах.
        void OutcomeLabel(Rect area, string text)
        {
            Vector2 size = popupStyle.CalcSize(new GUIContent(text));
            float width = size.x + popupStyle.fontSize * 0.8f, height = popupStyle.fontSize * 1.3f;
            GUI.color = PlaqueFill;
            GUI.DrawTexture(new Rect(area.center.x - width * 0.5f, area.center.y - height * 0.5f, width, height), Texture2D.whiteTexture);
            GUI.color = Color.white;
            OutlinedLabel(area, text, popupStyle);
        }

        static Color PointsColor(int points, int max)
        {
            return points >= max ? Good : (points > 0 ? Okay : Bad);
        }

        // Два элемента посередине верхней плашки: цвет по набранному, рамка у текущего.
        void DrawElementPips(Rect plaque, float s)
        {
            float size = 36f * s, gap = 16f * s;
            int count = elementPoints.Length;
            float total = count * size + (count - 1) * gap;
            float x0 = plaque.x + (plaque.width - total) * 0.5f, y0 = plaque.y + (plaque.height - size) * 0.5f;
            for (int i = 0; i < count; i++)
            {
                Color c = elementPoints[i] < 0 ? Idle : PointsColor(elementPoints[i], elementMax[i]);
                Pip(new Rect(x0 + i * (size + gap), y0, size, size), c, rules != null && !rules.Over && i == (int)shown, 4f);
            }
        }

        // Шкалы внизу (без подсказок: правила показаны в обучении).
        void DrawBottom(float s)
        {
            float w = Screen.width, h = Screen.height;
            float plaqueW = Mathf.Min(w * 0.94f, 1180f * s);
            var bottom = new Rect((w - plaqueW) * 0.5f, h - 20f * s - 112f * s, plaqueW, 112f * s);
            Plaque(bottom, s);
            float pad = 40f * s, barW = (bottom.width - pad * 3f) * 0.5f, barH = 22f * s, y = bottom.y + 72f * s;
            var left = new Rect(bottom.x + pad, y, barW, barH);
            var right = new Rect(bottom.x + pad * 2f + barW, y, barW, barH);
            float first = muscles.First ?? 0f, second = muscles.Second ?? 0f;
            const string muscle = "МЫШЦА";
            if (shown == FootballElement.Gates)
            {
                DrawBar(left, muscle, Mathf.Max(first, second), Okay, -1f, s);
                DrawBar(right, "СИЛА УДАРА", lastForce, lastForce >= tuning.MinForce ? Good : Bad, tuning.MinForce, s);
            }
            else if (mode == SensorMode.Two)
            {
                DrawBar(left, NeurotlonTexts.SensorLeft.ToUpper(), first, Okay, -1f, s);
                DrawBar(right, NeurotlonTexts.SensorRight.ToUpper(), second, Cyan, -1f, s);
            }
            else
            {
                var snake = rules != null ? rules.Current as SnakeElement : null;
                DrawBar(left, muscle, first, Okay, -1f, s);
                DrawBar(right, "ГДЕ МЯЧ", snake != null ? snake.X / (2f * tuning.LateralMax) + 0.5f : 0.5f, Cyan, -1f, s);
            }
        }

        void DrawBar(Rect area, string label, float value, Color color, float threshold, float s)
        {
            labelStyle.alignment = TextAnchor.LowerLeft;
            OutlinedLabel(new Rect(area.x, area.y - 36f * s, area.width, 34f * s), label, labelStyle);
            GUI.color = new Color(0.12f, 0.16f, 0.26f, 1f);
            GUI.DrawTexture(area, Texture2D.whiteTexture);
            GUI.color = color;
            GUI.DrawTexture(new Rect(area.x, area.y, area.width * Mathf.Clamp01(value), area.height), Texture2D.whiteTexture);
            if (threshold >= 0f)
            {
                GUI.color = Color.white;
                GUI.DrawTexture(new Rect(area.x + area.width * threshold - 3f * s, area.y - 8f * s, 6f * s, area.height + 16f * s), Texture2D.whiteTexture);
            }
            GUI.color = Color.white;
        }

        static void Plaque(Rect area, float s)
        {
            float b = Mathf.Max(3f, 4f * s);
            GUI.color = PlaqueEdge;
            GUI.DrawTexture(area, Texture2D.whiteTexture);
            GUI.color = PlaqueFill;
            GUI.DrawTexture(new Rect(area.x + b, area.y + b, area.width - 2f * b, area.height - 2f * b), Texture2D.whiteTexture);
            GUI.color = Color.white;
        }

        void EnsureStyles(float s)
        {
            if (nameStyle == null)
            {
                nameStyle = new GUIStyle(GUI.skin.label) { fontStyle = FontStyle.Bold };
                scoreStyle = new GUIStyle(GUI.skin.label) { fontStyle = FontStyle.Bold };
                NeurotlonHud.SingleLine(scoreStyle);
                labelStyle = new GUIStyle(GUI.skin.label) { fontStyle = FontStyle.Bold };
                bigStyle = new GUIStyle(GUI.skin.label) { fontStyle = FontStyle.Bold };
                midStyle = new GUIStyle(GUI.skin.label) { fontStyle = FontStyle.Bold };
                popupStyle = new GUIStyle(GUI.skin.label) { fontStyle = FontStyle.Bold };
                foreach (var st in new[] { nameStyle, scoreStyle, labelStyle, bigStyle, midStyle })
                    st.normal.textColor = Cream;
            }
            nameStyle.fontSize = Mathf.RoundToInt(38f * s);
            scoreStyle.fontSize = Mathf.RoundToInt(48f * s);
            labelStyle.fontSize = Mathf.RoundToInt(24f * s);
            bigStyle.fontSize = Mathf.RoundToInt(78f * s);
            midStyle.fontSize = Mathf.RoundToInt(32f * s);
            popupStyle.fontSize = Mathf.RoundToInt(120f * s);
        }

        // ---------- тексты ----------

        string PlayerName()
        {
            if (Launch == null) return "";
            var p = Launch.Participants[0];
            return string.IsNullOrEmpty(p.display_name) ? p.code : p.display_name;
        }

        static string IntroTitle(FootballElement e)
        {
            return e == FootballElement.Gates ? "ЗАБЕЙТЕ ГОЛ" : "ОБОЙДИТЕ КОНУСЫ";
        }

        static string ResultText(FootballElement e, int points, int max)
        {
            return (e == FootballElement.Gates ? "Голы: " : "Конусы: ") + points + " из " + max;
        }

        static string ReadArg(string name)
        {
            string[] args = System.Environment.GetCommandLineArgs();
            for (int i = 0; i < args.Length - 1; i++)
                if (args[i] == name) return args[i + 1];
            return null;
        }
    }
}
