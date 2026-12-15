using System.Collections.Generic;
using UnityEngine;

namespace Neurotlon.Games.Darts
{
    // Дартс от первого лица. Точка прицела «гуляет» внутри окружности вокруг мишени; окружность сужается,
    // пока глаза закрыты (ЭЭГ, сигнал `eeg`, DartsEyesCircle); бросок по рывку мышцы с датчиком (ЭМГ, сигнал `emg`) с силой. Запуск, мост, калибровку, отсчёт, таймер, Esc, паузу и запись
    // результата делает NeurotlonGame; здесь правила (DartsRules), картинка, звук и экран игрока.
    //
    // Раскладка экрана: сверху полоса (имя, броски, очки; в тренировке «Тренировка»), снизу полоса (две шкалы), мишень между ними;
    // поверх мишени рисуются только прицел и результат броска рядом с ней.
    public sealed class DartsGame : NeurotlonGame
    {
        static readonly Vector3 HandOffset = new Vector3(0.21f, -0.10f, 0.55f);   // дротик в руке относительно камеры
        const int DotsPerRow = 5;                                                   // квадратиков бросков в ряду плашки
        const float ArcHeight = 0.22f;                                              // дуга полёта: дротик чуть провисает
        const float EmbedDepth = 0.012f;                                            // на сколько острие входит в мишень
        const float PopupSeconds = 1.1f;
        const float DropDepth = 0.45f;                                              // насколько ниже центра мишени падает слабый бросок
        const float WallDepth = 0.07f;                                              // стена за мишенью: бросок мимо мишени втыкается в неё
        const float TrialBannerAt = 0.165f;                                         // плашка пробы между верхней плашкой и окружностью
        const float AboveBoardAt = 0.165f;                                          // крупные надписи кита: над мишенью, не на ней

        // Окружность прицела: вокруг центра светлый круг с обводкой, снаружи мишень затемнена. Пока глаза закрыты,
        // круг сужается. Точка прицела гуляет внутри него.
        // Зоны очков нарисованы на самой мишени (ArtSource/Darts/make_face.py, радиусы из DartsTuning).
        // Окружность прицела и точка белые в тёмной обводке: читаются и на зелёном, и на оранжевом, и на красном.
        const float CircleOutline = 0.0090f;         // обводка шире линии: окружность видно на любой зоне
        const float DimRadius = 0.40f;              // затемнение доходит до пробкового кольца вокруг мишени
        const float SpotlightSoft = 0.03f;
        const float CircleWidth = 0.0055f;
        const float ReticleRadius = 0.020f;
        const float ReticleWidth = 0.009f;
        const float OutlineExtra = 0.008f;
        const float DotRadius = 0.0075f;
        const int RingSegments = 64;

        [Header("Объекты сцены")]
        [SerializeField] Transform board;           // центр мишени; лицом к камере, x вправо, y вверх
        [SerializeField] Transform heldDart;        // дротик в руке (+Z — куда смотрит острие)
        [SerializeField] Transform dartTemplate;    // шаблон для воткнутых дротиков (отключён в сцене)
        [SerializeField] Camera viewCamera;
        [SerializeField] DartsSounds sounds;
        [SerializeField] Material reticleMaterial;  // прозрачный материал без освещения для прицела
        [SerializeField] Material spotlightMaterial; // шейдер Neurotlon/DartsSpotlight: затемнение с круглой дырой

        static readonly Color Ink = new Color(0.02f, 0.02f, 0.05f, 0.92f);
        static readonly Color Brass = new Color(0.84f, 0.66f, 0.35f, 1f);
        static readonly Color Cream = new Color(0.96f, 0.89f, 0.74f, 1f);
        static readonly Color PlaqueFill = new Color(0.09f, 0.055f, 0.035f, 0.90f);
        static readonly Color Cyan = new Color(0.3f, 0.9f, 1f, 1f);
        static readonly Color ReticleColor = Color.white;
        // цвета очков; на лице мишени (make_face.py) те же тона, чуть темнее
        static readonly Color ZoneTwo = new Color(0.15f, 1f, 0.40f, 1f);
        static readonly Color ZoneOne = new Color(1f, 0.56f, 0.04f, 1f);
        static readonly Color ZoneZero = new Color(0.95f, 0.35f, 0.35f, 1f);       // «мимо»: тот же красный, что у квадратика броска

        readonly DartsTuning tuning = new DartsTuning();
        readonly List<Transform> stuck = new List<Transform>();
        readonly System.Random random = new System.Random();
        DartsRules rules;
        Transform flying;
        Vector3 flightStart;
        Vector3 hitPoint;
        IStrikeSource strikes;
        LineRenderer circleRing, circleBack;
        LineRenderer reticleRing, reticleBack;
        Transform dot, dotBack, dim;
        Material spotlight;
        float lastEmg;
        int finalPoints;                                           // что записано в результат: доигрывание их не меняет
        bool outro, lateDart;                                      // доигрывание; время вышло, пока дротик летел
        float popupTimer;
        int popupPoints;
        bool popupShort;
        readonly DartsTutorial dartsTutorial = new DartsTutorial();
        int[] debugScores = new int[0];                            // --debug-score N: только подпись очков на экране, в результат не идёт
        GUIStyle nameStyle, scoreStyle, labelStyle, popupStyle;

        void Awake()
        {
            debugScores = NeurotlonHud.ParseValues(DartsArgs.TextValue(System.Environment.GetCommandLineArgs(), DartsArgs.DebugScore));
            dim = SpotlightQuad();
            circleBack = Ring("КругПрицелаОбводка", CircleWidth + CircleOutline, Ink, 1);
            circleRing = Ring("КругПрицела", CircleWidth, ReticleColor, 2);
            reticleBack = Ring("ПрицелОбводка", ReticleWidth + OutlineExtra, Ink, 3);
            reticleRing = Ring("Прицел", ReticleWidth, ReticleColor, 4);
            Texture2D round = DiscTexture();
            dotBack = Quad("ТочкаОбводка", round, Ink, 4);
            dot = Quad("Точка", round, ReticleColor, 5);
            if (dartTemplate != null) dartTemplate.gameObject.SetActive(false);
            SetReticleVisible(false);
        }

        // --- что реализует игра ---

        protected override void OnLaunchLoaded()
        {
            tuning.Throws = Launch.DartsThrows;
            tuning.MinForce = Launch.ReachForce;
            tuning.CircleHoldSeconds = Launch.CircleHoldSeconds;
            tuning.CircleExpandSeconds = Launch.CircleExpandSeconds;
        }

        protected override bool ShowsSensorWarning { get { return true; } }

        protected override void OnGameStart()
        {
            StartRules(false);
        }

        protected override float VolunteerCallHeight { get { return AboveBoardAt; } }

        protected override float CountdownHeight { get { return AboveBoardAt; } }

        // Подсказка обучения стоит слева от мишени (там свободно), чтобы не закрывать её.
        protected override Rect TutorialHintArea
        {
            get { return new Rect(Screen.width * 0.03f, Screen.height * 0.34f, Screen.width * 0.28f, 0f); }
        }

        // Обучение: по шагу на механику, каждый пропускается Enter. Условия шагов в DartsTutorial.
        protected override string[] TutorialSteps()
        {
            return new[]
            {
                "Закройте глаза\nПока закрыты, круг сужается\nОткройте сами",
                "Закройте глаза: круг сузится\nОткройте сами\n" + (Bridge.BurstSupported
                    ? "Пока узкий — резко напрягите мышцу"
                    : "Напрягите мышцу выше линии\nПотом расслабьте"),
                "Напрягите мышцу сильнее\nПри слабом броске дротик не долетит",
            };
        }

        // Песочница шага: тренировочные правила, чистая мишень. Правила не двигаются, пока подсказку читают.
        protected override void OnTutorialStepStart(int index)
        {
            StartRules(true);
            dartsTutorial.Reset();
        }

        // Попытка началась (чтение закончилось или повтор): счётчики условия шага с нуля.
        protected override void OnTutorialTryStart(int index)
        {
            dartsTutorial.Reset();
        }

        protected override bool OnTutorialUpdate(int index, float dt)
        {
            Play(dt, index != DartsTutorial.EyesStep);      // на шаге про глаза бросков нет
            return ControlAllowed && dartsTutorial.Update(index, rules.Circle.IsNarrow);
        }

        // Под подсказкой: на шагах с бросками верхняя плашка тренировки, везде нижняя плашка с двумя шкалами.
        protected override void DrawTutorial(int index)
        {
            DrawPractice(index != DartsTutorial.EyesStep);
        }

        protected override void OnTutorialEnd()
        {
            EndRules();
        }

        // Проба: обычные броски сколько угодно, на тренировочных правилах (очки в результат не идут).
        protected override void OnTrialStart()
        {
            StartRules(true);
        }

        protected override void OnTrialUpdate(float dt)
        {
            Play(dt, true);
        }

        protected override void DrawTrial()
        {
            DrawPractice(true);
        }

        protected override void OnTrialEnd()
        {
            EndRules();
        }

        protected override float TrialBannerHeight { get { return TrialBannerAt; } }

        // Новые правила и источник рывков: тренировочные для обучения и пробы, зачётные для игры.
        void StartRules(bool practice)
        {
            ClearBoard();
            rules = new DartsRules(tuning, () => (float)random.NextDouble(), practice);
            rules.Raised += OnRulesEvent;
            strikes = new NeurotlonBridgeStrikeSource(Bridge, tuning.StrikeOnLevel, tuning.StrikeOffLevel, NeurotlonProtocol.SignalEmg)
            {
                StrikeTimeoutSeconds = tuning.StrikeTimeoutSeconds,
                IgnoreWithEyesClosed = true,            // бросок с закрытыми глазами не считается, попытка не тратится
            };
            strikes.Poll(0f, false);            // рывки, сделанные до начала, не считаются
            UpdateVisuals();                    // кольца и прицел сразу на местах
        }

        void EndRules()
        {
            ClearBoard();
            rules = null;
            strikes = null;
            SetReticleVisible(false);
            if (heldDart != null) heldDart.gameObject.SetActive(false);
        }

        // Один кадр с живыми сигналами: прицел, рывок, картинка. Пока управление не действует (карточка, «Готово»), глаза
        // не меняют круг и бросить нельзя; долетает только уже брошенный дротик.
        void Play(float dt, bool throwsAllowed)
        {
            TickPopup(dt);
            float? emg = Bridge.Value(NeurotlonProtocol.SignalEmg);
            if (emg.HasValue) lastEmg = emg.Value;
            if (ControlAllowed) rules.Step(dt, Bridge.Value(NeurotlonProtocol.SignalEeg), Bridge.EyesClosed);
            else rules.StepIdle(dt);
            float? force = strikes.Poll(dt, ControlAllowed && throwsAllowed && rules.ReadyToThrow);
            if (force.HasValue) rules.Throw(force.Value, strikes.LagSeconds);
            UpdateVisuals();
        }

        void TickPopup(float dt)
        {
            if (popupTimer > 0f) popupTimer -= dt;
        }

        void DrawPractice(bool withTop)
        {
            float s = Screen.height / 1080f;
            EnsureStyles(s);
            float plaqueW, px;
            PlaqueLayout(s, out px, out plaqueW);
            if (withTop) DrawPracticeTop(px, plaqueW, s);
            DrawBars(px, plaqueW, s);
            DrawPopup(s);
        }

        // Верхняя плашка обучения и тренировки: имя и подпись вместо счёта (бросков сколько угодно).
        void DrawPracticeTop(float px, float plaqueW, float s)
        {
            var top = new Rect(px, 22f * s, plaqueW, 92f * s);
            Plaque(top, s);
            DrawName(top, plaqueW, s);
            NeurotlonHud.SingleLine(scoreStyle);
            scoreStyle.alignment = TextAnchor.MiddleRight;
            Rect label = NeurotlonHud.RightAligned(top.xMax - 38f * s, top.y, top.height, NoScoreLabel, scoreStyle.fontSize, plaqueW * 0.2f);
            OutlinedLabel(label, NoScoreLabel, scoreStyle);
        }

        // Убрать воткнутые и летящие дротики: песочница не должна оставлять следов на мишени.
        void ClearBoard()
        {
            foreach (var dart in stuck) if (dart != null) Destroy(dart.gameObject);
            stuck.Clear();
            if (flying != null) Destroy(flying.gameObject);
            flying = null;
            popupTimer = 0f;
        }

        protected override void OnGameUpdate(float dt)
        {
            Play(dt, true);
            // последний дротик в мишени: результат пишется сразу, картинка доигрывается
            if (rules.ThrowsMade >= tuning.Throws && rules.Phase != DartsPhase.Flying) FinishGame();
        }

        protected override float OutroSeconds { get { return tuning.OutroSeconds; } }

        // Дротик долетает (если время вышло в полёте, очки за него уже не идут), прицел и рука убраны.
        protected override void OnFinishedUpdate(float dt)
        {
            if (rules == null) return;
            if (!outro)
            {
                outro = true;
                lateDart = rules.Phase == DartsPhase.Flying;
            }
            if (rules.Phase == DartsPhase.Flying || rules.Phase == DartsPhase.Showing) rules.Step(dt, null);   // долёт, звук конца
            UpdateVisuals();
            SetReticleVisible(false);
            if (heldDart != null) heldDart.gameObject.SetActive(false);
            if (popupTimer > 0f) popupTimer = lateDart ? 0f : PopupSeconds;            // очки последнего броска видны до итога
        }

        protected override IList<ResultEntryData> BuildResult()
        {
            return new List<ResultEntryData>
            {
                NeurotlonResult.Completed(Launch.Participants[0].code, finalPoints = rules.ResultPoints(Launch.MaxPoints)),
            };
        }

        protected override bool DrawsOwnTimer { get { return true; } }

        protected override string FinishedMessage()
        {
            if (rules == null) return base.FinishedMessage();
            int best = tuning.Throws * 2;
            if (Launch.MaxPoints > 0) best = Mathf.Min(best, Launch.MaxPoints);
            return "Ваши очки: " + finalPoints + " из " + best;
        }

        // --- экран игрока ---

        protected override void DrawGame()
        {
            float s = Screen.height / 1080f;
            EnsureStyles(s);
            float plaqueW, px;
            PlaqueLayout(s, out px, out plaqueW);

            // верхняя плашка: имя слева, броски по центру, таймер справа от центра, очки у правого края
            var top = new Rect(px, 22f * s, plaqueW, 92f * s);
            Plaque(top, s);
            DrawName(top, plaqueW, s);
            DrawThrowDots(top, s);

            // Очки прижаты к правому краю, число растёт влево; таймер сдвигается влево, если очки подходят вплотную.
            NeurotlonHud.SingleLine(scoreStyle);
            scoreStyle.alignment = TextAnchor.MiddleRight;
            int shownScore = debugScores.Length > 0 ? NeurotlonHud.Cycle(debugScores, Time.unscaledTime, 3f)
                : outro ? finalPoints : (rules != null ? rules.Score : 0);
            Rect scoreRect = NeurotlonHud.RightAligned(top.xMax - 38f * s, top.y, top.height,
                NeurotlonHud.ScoreText(shownScore), scoreStyle.fontSize, plaqueW * 0.2f);
            OutlinedLabel(scoreRect, NeurotlonHud.ScoreText(shownScore), scoreStyle);

            float timerW = 150f * s;
            scoreStyle.alignment = TextAnchor.MiddleLeft;
            OutlinedLabel(new Rect(Mathf.Min(top.center.x + 150f * s, scoreRect.x - timerW), top.y, timerW, top.height),
                TimerText(), scoreStyle);

            DrawBars(px, plaqueW, s);
            DrawPopup(s);
        }

        // Имя слева в плашке: длинное идёт в две строки по словам или мельче, слово не разрывается.
        void DrawName(Rect plaque, float plaqueW, float s)
        {
            nameStyle.alignment = TextAnchor.MiddleLeft;
            nameStyle.wordWrap = false;
            var area = new Rect(plaque.x + 38f * s, plaque.y, plaqueW * 0.3f, plaque.height);
            string text;
            int size;
            NeurotlonHud.FitNameStyle(nameStyle, PlayerName(), area.width, out text, out size);
            nameStyle.fontSize = size;
            OutlinedLabel(area, text, nameStyle);
        }

        // Общая ширина и левый край плашек экрана (верхней и нижней).
        static void PlaqueLayout(float s, out float px, out float plaqueW)
        {
            plaqueW = Mathf.Min(Screen.width * 0.94f, 1400f * s);
            px = (Screen.width - plaqueW) * 0.5f;
        }

        // Нижняя плашка: две шкалы рядом (круг и мышца с линией порога). У круга линия «узкий» только на шаге обучения
        // про глаза.
        void DrawBars(float px, float plaqueW, float s)
        {
            float h = Screen.height;
            var bottom = new Rect(px, h - 22f * s - 124f * s, plaqueW, 124f * s);
            Plaque(bottom, s);
            float pad = 40f * s, barW = (plaqueW - pad * 3f) * 0.5f, barH = 22f * s, y = bottom.y + 72f * s;
            bool eyesStep = CurrentStage == Stage.Tutorial && TutorialIndex == DartsTutorial.EyesStep;
            float narrow = rules != null ? rules.Circle.Narrowness : 0f;
            DrawBar(new Rect(bottom.x + pad, y, barW, barH), "КРУГ", narrow,
                eyesStep && rules != null && rules.Circle.IsNarrow ? new Color(0.4f, 1f, 0.5f) : Cyan,
                eyesStep ? tuning.NarrowFrom : -1f, s);
            DrawBar(new Rect(bottom.x + pad * 2f + barW, y, barW, barH), "СИЛА БРОСКА", lastEmg,
                lastEmg >= tuning.MinForce ? new Color(0.4f, 1f, 0.5f) : new Color(1f, 0.75f, 0.2f), tuning.MinForce, s);
        }

        void DrawPopup(float s)
        {
            float w = Screen.width, h = Screen.height;
            // результат броска справа от мишени, не на ней
            if (popupTimer > 0f)
            {
                float a = Mathf.Clamp01(popupTimer / 0.4f);
                Color c = popupPoints >= 2 ? new Color(0.4f, 1f, 0.5f) : (popupPoints == 1 ? new Color(1f, 0.9f, 0.3f) : new Color(1f, 0.45f, 0.45f));
                c.a = a;
                popupStyle.normal.textColor = c;
                if (popupShort) popupStyle.fontSize = Mathf.RoundToInt(60f * s);      // длинная надпись мельче
                NeurotlonHud.SingleLine(popupStyle);
                string text = popupShort ? "не долетел:\nсильнее" : (popupPoints > 0 ? "+" + popupPoints : "мимо");
                float tall = (popupShort ? 180f : 120f) * s;          // две строки: в одну не помещается у края экрана
                OutlinedLabel(new Rect(w * 0.5f + h * 0.36f, h * 0.5f - tall * 0.5f, w * 0.2f, tall), text, popupStyle);
            }
        }

        // --- внутреннее ---

        string PlayerName()
        {
            if (Launch == null) return "";
            var p = Launch.Participants[0];
            return string.IsNullOrEmpty(p.display_name) ? p.code : p.display_name;
        }

        void OnRulesEvent(DartsEvent e)
        {
            if (sounds != null) sounds.Play(e);
            if (CurrentStage == Stage.Tutorial) dartsTutorial.NoteEvent(e);
            if (e.Kind == DartsEventKind.Throw) BeginFlight();
            else if (e.Kind == DartsEventKind.Hit) OnLanded(e);
        }

        void BeginFlight()
        {
            hitPoint = BoardPoint(rules.HitX, rules.HitZ);
            if (new Vector2(rules.HitX, rules.HitZ).magnitude > tuning.BoardRadius) hitPoint += board.forward * WallDepth;
            flightStart = HeldPosition();
            flying = Instantiate(dartTemplate, flightStart, Quaternion.identity, transform);
            flying.gameObject.SetActive(true);
        }

        void OnLanded(DartsEvent e)
        {
            if (flying != null)
            {
                if (e.Short) Destroy(flying.gameObject);        // недолетевший дротик упал и в мишени не остаётся
                else
                {
                    float tilt = ((float)random.NextDouble() - 0.5f) * 10f;
                    float tiltUp = ((float)random.NextDouble() - 0.5f) * 10f;
                    flying.position = hitPoint + board.forward * EmbedDepth;     // острие чуть входит в мишень
                    flying.rotation = Quaternion.LookRotation(board.forward, Vector3.up) * Quaternion.Euler(tiltUp, tilt, 0f);
                    stuck.Add(flying);
                }
                flying = null;
            }
            popupPoints = e.Points;
            popupShort = e.Short;
            popupTimer = PopupSeconds;
        }

        Vector3 BoardPoint(float x, float z)
        {
            return board.position + board.right * x + board.up * z;
        }

        // Где кончается полёт: в мишени, а у слабого броска перед ней и ниже.
        Vector3 FlightEnd()
        {
            if (!rules.ShortThrow) return hitPoint + board.forward * EmbedDepth;
            Vector3 end = Vector3.Lerp(flightStart, hitPoint, rules.Reach);
            end.y = board.position.y - DropDepth;
            return end;
        }

        Vector3 HeldPosition()
        {
            return viewCamera.transform.TransformPoint(HandOffset);
        }

        void UpdateVisuals()
        {
            Vector3 aim = BoardPoint(rules.AimX, rules.AimZ);
            bool aiming = rules.Phase == DartsPhase.Aiming;
            SetReticleVisible(rules.Phase != DartsPhase.Over);
            // после рывка прицел стоит там, куда направлен бросок
            bool thrown = rules.Phase == DartsPhase.Flying || rules.Phase == DartsPhase.Showing;
            UpdateReticle(thrown ? BoardPoint(rules.HitX, rules.HitZ) : aim);
            if (heldDart != null) heldDart.gameObject.SetActive(aiming);
            if (aiming && heldDart != null)
            {
                Vector3 p = HeldPosition() + Vector3.up * 0.006f * Mathf.Sin(Time.unscaledTime * 2.1f);
                heldDart.position = p;
                heldDart.rotation = Quaternion.LookRotation(aim - p, Vector3.up);
            }
            if (rules.Phase == DartsPhase.Flying && flying != null)
            {
                float t = rules.Progress;
                Vector3 end = FlightEnd();
                Vector3 mid = (flightStart + end) * 0.5f + Vector3.up * ArcHeight;
                flying.position = Bezier(flightStart, mid, end, t);
                Vector3 dir = Bezier(flightStart, mid, end, Mathf.Min(1f, t + 0.02f)) - flying.position;
                if (dir.sqrMagnitude > 1e-8f) flying.rotation = Quaternion.LookRotation(dir, Vector3.up);
            }
        }

        static Vector3 Bezier(Vector3 a, Vector3 b, Vector3 c, float t)
        {
            float u = 1f - t;
            return u * u * a + 2f * u * t * b + t * t * c;
        }

        void UpdateReticle(Vector3 aim)
        {
            Vector3 toCamera = -board.forward * 0.010f;
            Vector3 r = board.right, u = board.up;
            Vector3 p = aim + toCamera * 2f;
            Vector3 zoneCenter = board.position + toCamera * 0.8f;
            Face(dim, zoneCenter, DimRadius);
            spotlight.SetFloat("_Radius", rules.Radius);          // светлый круг = окружность прицела
            SetCircle(circleBack, zoneCenter + toCamera * 0.1f, r, u, rules.Radius);
            SetCircle(circleRing, zoneCenter + toCamera * 0.3f, r, u, rules.Radius);
            SetCircle(reticleBack, p, r, u, ReticleRadius);
            SetCircle(reticleRing, p + toCamera * 0.2f, r, u, ReticleRadius);
            Face(dotBack, p + toCamera * 0.5f, DotRadius + OutlineExtra * 0.6f);
            Face(dot, p + toCamera * 0.7f, DotRadius);
        }

        void Face(Transform quad, Vector3 position, float radius)
        {
            quad.position = position;
            quad.rotation = Quaternion.LookRotation(board.forward, board.up);
            quad.localScale = new Vector3(radius * 2f, radius * 2f, 1f);
        }

        void SetReticleVisible(bool visible)
        {
            if (dot == null) return;
            reticleRing.enabled = reticleBack.enabled = visible;
            circleRing.enabled = circleBack.enabled = visible;
            dim.gameObject.SetActive(visible);
            dot.gameObject.SetActive(visible);
            dotBack.gameObject.SetActive(visible);
        }

        LineRenderer Ring(string name, float width, Color color, int order)
        {
            var go = new GameObject(name);
            go.transform.SetParent(transform, false);
            var lr = go.AddComponent<LineRenderer>();
            lr.useWorldSpace = true;
            lr.loop = true;
            lr.positionCount = RingSegments;
            lr.startWidth = lr.endWidth = width;
            lr.startColor = lr.endColor = color;
            lr.sharedMaterial = reticleMaterial;
            lr.shadowCastingMode = UnityEngine.Rendering.ShadowCastingMode.Off;
            lr.receiveShadows = false;
            lr.sortingOrder = order;
            return lr;
        }

        // Квадрат на мишени с шейдером прожектора; радиус светлого круга выставляется каждый кадр.
        Transform SpotlightQuad()
        {
            var go = GameObject.CreatePrimitive(PrimitiveType.Quad);
            go.name = "Прожектор";
            go.transform.SetParent(transform, false);
            Destroy(go.GetComponent<Collider>());
            spotlight = new Material(spotlightMaterial);
            spotlight.SetFloat("_Extent", DimRadius);
            spotlight.SetFloat("_Soft", SpotlightSoft);
            var renderer = go.GetComponent<MeshRenderer>();
            renderer.sharedMaterial = spotlight;
            renderer.shadowCastingMode = UnityEngine.Rendering.ShadowCastingMode.Off;
            renderer.receiveShadows = false;
            renderer.sortingOrder = 0;
            return go.transform;
        }

        static void SetCircle(LineRenderer lr, Vector3 center, Vector3 right, Vector3 up, float radius)
        {
            for (int i = 0; i < RingSegments; i++)
            {
                float a = i * Mathf.PI * 2f / RingSegments;
                lr.SetPosition(i, center + (right * Mathf.Cos(a) + up * Mathf.Sin(a)) * radius);
            }
        }

        Transform Quad(string name, Texture2D texture, Color color, int order)
        {
            var go = GameObject.CreatePrimitive(PrimitiveType.Quad);
            go.name = name;
            go.transform.SetParent(transform, false);
            Destroy(go.GetComponent<Collider>());
            var renderer = go.GetComponent<MeshRenderer>();
            var material = new Material(reticleMaterial);
            material.mainTexture = texture;
            material.color = color;
            renderer.sharedMaterial = material;
            renderer.shadowCastingMode = UnityEngine.Rendering.ShadowCastingMode.Off;
            renderer.receiveShadows = false;
            renderer.sortingOrder = order;
            return go.transform;
        }

        // Круглая текстура с мягким краем: зона разброса рисуется заливкой, без тонких контуров.
        static Texture2D DiscTexture()
        {
            const int size = 128;
            var tex = new Texture2D(size, size, TextureFormat.RGBA32, true);
            tex.wrapMode = TextureWrapMode.Clamp;
            var pixels = new Color32[size * size];
            for (int y = 0; y < size; y++)
            {
                for (int x = 0; x < size; x++)
                {
                    float dx = (x + 0.5f) / size * 2f - 1f, dy = (y + 0.5f) / size * 2f - 1f;
                    float d = Mathf.Sqrt(dx * dx + dy * dy);
                    byte a = (byte)(255f * Mathf.Clamp01((1f - d) / 0.06f));
                    pixels[y * size + x] = new Color32(255, 255, 255, a);
                }
            }
            tex.SetPixels32(pixels);
            tex.Apply();
            return tex;
        }

        void EnsureStyles(float s)
        {
            if (nameStyle == null)
            {
                nameStyle = new GUIStyle(GUI.skin.label) { fontStyle = FontStyle.Bold };
                scoreStyle = new GUIStyle(GUI.skin.label) { fontStyle = FontStyle.Bold };
                labelStyle = new GUIStyle(GUI.skin.label) { fontStyle = FontStyle.Bold, alignment = TextAnchor.LowerLeft };
                popupStyle = new GUIStyle(GUI.skin.label) { fontStyle = FontStyle.Bold, alignment = TextAnchor.MiddleLeft };
                nameStyle.normal.textColor = scoreStyle.normal.textColor = Cream;
                labelStyle.normal.textColor = Cream;
            }
            nameStyle.fontSize = Mathf.RoundToInt(40f * s);
            scoreStyle.fontSize = Mathf.RoundToInt(52f * s);
            labelStyle.fontSize = Mathf.RoundToInt(24f * s);
            popupStyle.fontSize = Mathf.RoundToInt(96f * s);
        }

        // Латунная плашка с тёмной вставкой: единый вид всех панелей экрана.
        static void Plaque(Rect area, float s)
        {
            float b = Mathf.Max(3f, 4f * s);
            GUI.color = Brass;
            GUI.DrawTexture(area, Texture2D.whiteTexture);
            GUI.color = PlaqueFill;
            GUI.DrawTexture(new Rect(area.x + b, area.y + b, area.width - 2f * b, area.height - 2f * b), Texture2D.whiteTexture);
            GUI.color = Color.white;
        }

        void DrawThrowDots(Rect plaque, float s)
        {
            // до пяти бросков в один ряд, больше: два ряда помельче, чтобы не налезать на имя и таймер
            bool twoRows = tuning.Throws > DotsPerRow;
            int perRow = twoRows ? DotsPerRow : tuning.Throws, rows = twoRows ? 2 : 1;
            float size = (twoRows ? 28f : 38f) * s, gap = (twoRows ? 12f : 18f) * s;
            float total = perRow * size + (perRow - 1) * gap;
            float x0 = plaque.x + (plaque.width - total) * 0.5f, y0 = plaque.y + (plaque.height - rows * size - (rows - 1) * gap) * 0.5f;
            for (int i = 0; i < tuning.Throws; i++)
            {
                float x = x0 + i % perRow * (size + gap), y = y0 + i / perRow * (size + gap);
                int result = rules != null ? rules.ResultOf(i) : -1;
                Color c = result < 0 ? new Color(0.30f, 0.22f, 0.16f) : (result >= 2 ? ZoneTwo : (result == 1 ? ZoneOne : ZoneZero));
                GUI.color = Ink;
                GUI.DrawTexture(new Rect(x - 3f, y - 3f, size + 6f, size + 6f), Texture2D.whiteTexture);
                GUI.color = c;
                GUI.DrawTexture(new Rect(x, y, size, size), Texture2D.whiteTexture);
            }
            GUI.color = Color.white;
        }

        void DrawBar(Rect area, string label, float value, Color color, float threshold, float s)
        {
            OutlinedLabel(new Rect(area.x, area.y - 40f * s, area.width, 38f * s), label, labelStyle);
            GUI.color = new Color(0.20f, 0.14f, 0.10f, 1f);
            GUI.DrawTexture(area, Texture2D.whiteTexture);
            GUI.color = color;
            GUI.DrawTexture(new Rect(area.x, area.y, area.width * Mathf.Clamp01(value), area.height), Texture2D.whiteTexture);
            if (threshold >= 0f)        // линия порога: долёт броска или шаг обучения про глаза
            {
                GUI.color = Color.white;
                GUI.DrawTexture(new Rect(area.x + area.width * threshold - 3f * s, area.y - 8f * s, 6f * s, area.height + 16f * s), Texture2D.whiteTexture);
            }
            GUI.color = Color.white;
        }
    }
}
