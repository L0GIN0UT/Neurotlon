using System;
using System.Collections.Generic;
using UnityEngine;

namespace Neurotlon.Games.Pong
{
    // Понг для двух игроков на стенде. Каждый управляет ракеткой силой своего ЭМГ-сигнала (0…1 = от края до края).
    // Запуск, мост, калибровку, отсчёт, таймер, Esc, паузу и запись результата делает NeurotlonGame;
    // здесь — правила (PongRules), картинка, звук и табло.
    public sealed class PongGame : NeurotlonGame
    {
        const float FollowSmoothSeconds = 0.11f; // за сколько примерно ракетка догоняет сигнал; больше — плавнее и ленивее
        const float MaxPaddleSpeed = 5f;         // м/с, предел скорости ракетки
        const float PaddleCenterHeight = 0.16f; // центр ракетки над столом
        const float BallArcHeight = 0.16f;      // высота дуги мяча над столом (выше сетки)
        const float FloorBallHeight = 0.03f;
        const float ServeTossHeight = 0.20f;     // высота подброса мяча на подаче
        const float EndDelaySeconds = 1.8f;     // пауза после последнего очка, потом результат
        const float HitPulseSeconds = 0.45f;    // длительность удара ракетки при отбитии
        const float BallVisualScale = 1.6f;      // мяч на экране крупнее настоящего, иначе зрителям не виден; правила те же
        // Кегли экрана игроков при высоте 1080; дальше растут и уменьшаются вместе с высотой.
        const float NameFont = 36f;
        const float SensorFont = 24f;
        const float StatusFont = 32f;

        [Header("Объекты сцены")]
        [SerializeField] Transform ball;
        [SerializeField] Transform paddleLeft;
        [SerializeField] Transform paddleRight;
        [SerializeField] Transform paddleLeftFpv;     // копии ракеток для камер игроков (вид от первого лица)
        [SerializeField] Transform paddleRightFpv;
        [SerializeField] PongScoreboard scoreboard;
        [SerializeField] PongSounds sounds;
        [SerializeField] PongDisplays displays;
        [SerializeField] float tableTop = 0.76f;

        readonly PongTuning tuning = new PongTuning();
        readonly PongTutorial tutorialState = new PongTutorial();   // условия шагов обучения у обоих игроков
        PongRules rules;                         // в обучении и пробе здесь песочница (null на шаге «Ракетка»); настоящие правила создаёт OnGameStart
        bool practiceRules;                      // rules — песочница: её очки на экран и в результат не идут
        bool hasDebugScore;                      // --debug-score: на экране вместо настоящего счёта, в результат не попадает
        int debugScoreLeft;
        int debugScoreRight;
        LaunchParticipant playerLeft;
        LaunchParticipant playerRight;
        string signalLeft;
        string signalRight;
        float levelLeft = 0.5f;                  // последний сигнал игрока: шкала мышцы и цель ракетки
        float levelRight = 0.5f;
        float zLeft;
        float zRight;
        float zLeftVelocity;
        float zRightVelocity;
        float pulseLeft;
        float pulseRight;
        readonly PaddleAnimator animLeft = new PaddleAnimator(Side.Left, PaddleView.Audience);
        readonly PaddleAnimator animRight = new PaddleAnimator(Side.Right, PaddleView.Audience);
        readonly PaddleAnimator animLeftFpv = new PaddleAnimator(Side.Left, PaddleView.FirstPerson);
        readonly PaddleAnimator animRightFpv = new PaddleAnimator(Side.Right, PaddleView.FirstPerson);
        float ballY;
        float previousArcSign = 1f;
        float endTimer;
        GUIStyle hudName, hudScore, tensionStyle, cardStyle;
        static readonly Color ReadyColor = new Color(0.55f, 0.95f, 0.55f);    // как «Готово» кита
        const float MatchIntroSeconds = 3f;
        const float CardLineSpacing = 1.15f;     // шаг строк в долях кегля
        float matchIntroLeft;
        const string TensionLabelLeft = "ДАТЧИК ИГРОКА 1";
        const string TensionLabelRight = "ДАТЧИК ИГРОКА 2";

        void Awake()
        {
            ballY = tableTop + BallRadius() + BallArcHeight;
            hasDebugScore = PongScoreLayout.TryParseDebugScore(Environment.GetCommandLineArgs(), out debugScoreLeft, out debugScoreRight);
            PlaceObjects();
            if (ball != null) ball.localScale *= BallVisualScale;
        }

        void LateUpdate()
        {
            if (LaunchFailed && scoreboard != null)
                scoreboard.Show("", "", "", "", NeurotlonTexts.LaunchFailed.ToUpperInvariant(), NeurotlonTexts.CallVolunteer);
            if (Launch == null) return;
            if (playerLeft == null) ResolvePlayers();
            if (scoreboard != null) scoreboard.Show(NameOf(playerLeft), NameOf(playerRight), BoardScore(Side.Left), BoardScore(Side.Right), Caption(), Hint());
        }

        // --- что реализует игра ---

        protected override void OnLaunchLoaded()
        {
            PongMatchArgs.Apply(Launch, Environment.GetCommandLineArgs(), tuning);
        }

        protected override void OnGameStart()
        {
            if (playerLeft == null) ResolvePlayers();
            practiceRules = false;
            rules = CreateRules(tuning);
            rules.Raised += OnRulesEvent;
            pulseLeft = 0f;
            pulseRight = 0f;
            zLeft = 0f;
            zRight = 0f;
            levelLeft = 0.5f;
            levelRight = 0.5f;
            matchIntroLeft = MatchIntroSeconds;                 // «официальное» начало: карточка матча, розыгрыш ещё не идёт
        }

        // Переходы понга: карточка матча, объявление сета, конец матча.
        protected override bool InGameTransition
        {
            get { return matchIntroLeft > 0f || (rules != null && rules.BetweenSets); }
        }

        // Обучение: механики понга по очереди, у обоих игроков одновременно. Шаг засчитан, когда механика сработала у обоих.
        protected override string[] TutorialSteps()
        {
            return PongTutorial.Texts(tuning.SetPoints, tuning.Sets);
        }

        // Песочница: на шаге «Ракетка» мяча нет, на остальных идёт розыгрыш на отдельных правилах (очки в результат не идут).
        protected override void OnTutorialStepStart(int index)
        {
            if (playerLeft == null) ResolvePlayers();
            tutorialState.StartStep(index);
            pulseLeft = 0f;
            pulseRight = 0f;
            practiceRules = true;
            if (index == PongTutorial.PaddleStep)
            {
                rules = null;
                return;
            }
            rules = CreateRules(tuning.Practice());
            rules.Raised += OnTutorialRulesEvent;
            tutorialState.OnRulesEvent(PongEventKind.Serve, rules.Server);     // первую подачу конструктор поднял до подписки
        }

        protected override bool OnTutorialUpdate(int index, float dt)
        {
            float? l = Bridge.Value(signalLeft);
            float? r = Bridge.Value(signalRight);
            int done = tutorialState.SidesDone(index);
            if (ControlAllowed) tutorialState.StepSignals(l, r);     // карточка и «Готово» в шаг не засчитываются
            Advance(l, r, dt);
            // справился один из двоих: время попытки идёт заново, волонтёра не зовут
            if (tutorialState.SidesDone(index) > done) NoteTutorialProgress();
            return tutorialState.IsDone(index);
        }

        protected override void DrawTutorial(int index)
        {
            DrawScoreHeader();
            DrawTensionBars();
            DrawReadySides(index);
        }

        // Кто из двоих уже справился: «Готово» на его половине, пока второй пробует.
        void DrawReadySides(int step)
        {
            if (displays != null && !displays.ShowsPlayers) return;
            if (!ControlAllowed || tutorialState.IsDone(step)) return;
            Rect area = PlayerArea();
            float s = HudScale(area);
            foreach (Side side in new[] { Side.Left, Side.Right })
            {
                if (!tutorialState.SideDone(step, side)) continue;
                float centre = area.x + area.width * (side == Side.Left ? 0.25f : 0.75f);
                DrawStatusLine(centre, area.y + area.height * 0.30f, NeurotlonTexts.TutorialDone, Mathf.RoundToInt(56f * s), ReadyColor);
            }
        }

        protected override void OnTutorialEnd()
        {
            tutorialState.Reset();
            practiceRules = false;
            rules = null;
            pulseLeft = 0f;
            pulseRight = 0f;
        }

        // Проба после обучения: оба играют свободно на отдельных правилах, счёт не идёт.
        protected override void OnTrialStart()
        {
            if (playerLeft == null) ResolvePlayers();
            pulseLeft = 0f;
            pulseRight = 0f;
            practiceRules = true;
            rules = CreateRules(tuning.Practice());
            rules.Raised += OnRulesEvent;
        }

        protected override void OnTrialUpdate(float dt)
        {
            Advance(Bridge.Value(signalLeft), Bridge.Value(signalRight), dt);
        }

        protected override void DrawTrial()
        {
            DrawScoreHeader();
            DrawTensionBars();
        }

        protected override void OnTrialEnd()
        {
            practiceRules = false;
            rules = null;
            pulseLeft = 0f;
            pulseRight = 0f;
            PlaceObjects();
        }

        // Кадр игры на любом этапе: ракетки за сигналом, шаг правил (если есть), картинка. Пока управление не действует,
        // ракетки стоят, мяч не подаётся и не летит в розыгрыше (шкалы показывают сигнал).
        void Advance(float? l, float? r, float dt)
        {
            if (l.HasValue) levelLeft = Mathf.Clamp01(l.Value);      // сигнала нет: ракетка стоит на месте
            if (r.HasValue) levelRight = Mathf.Clamp01(r.Value);
            if (ControlAllowed)
            {
                MovePaddles(dt);
                if (rules != null) rules.Step(dt, zLeft, zRight);
            }
            else
            {
                zLeftVelocity = 0f;
                zRightVelocity = 0f;
                if (rules != null) rules.StepIdle(dt);
            }
            pulseLeft = Mathf.Max(0f, pulseLeft - dt);
            pulseRight = Mathf.Max(0f, pulseRight - dt);
            PlaceObjects(dt);
        }

        PongRules CreateRules(PongTuning settings)
        {
            var random = new System.Random();
            return new PongRules(settings, () => (float)random.NextDouble(), Side.Left);
        }

        void OnTutorialRulesEvent(PongEvent e)
        {
            OnRulesEvent(e);
            tutorialState.OnRulesEvent(e.Kind, e.Side);
        }

        // Ракетки идут за сигналом: в обучении, пробе и матче одинаково.
        void MovePaddles(float dt)
        {
            // критическое затухание: плавно и без дрожи даже при шумном сигнале
            zLeft = Mathf.SmoothDamp(zLeft, PongRules.PaddleZ(Side.Left, levelLeft, tuning.PaddleRange), ref zLeftVelocity, FollowSmoothSeconds, MaxPaddleSpeed, dt);
            zRight = Mathf.SmoothDamp(zRight, PongRules.PaddleZ(Side.Right, levelRight, tuning.PaddleRange), ref zRightVelocity, FollowSmoothSeconds, MaxPaddleSpeed, dt);
        }

        protected override void OnGameUpdate(float dt)
        {
            float? l = Bridge.Value(signalLeft);
            float? r = Bridge.Value(signalRight);
            if (matchIntroLeft > 0f)
            {
                Advance(l, r, dt);                              // карточка матча: ракетки, мяч и счёт ждут её конца
                matchIntroLeft -= dt;
                return;
            }
            Advance(l, r, dt);
            if (rules.Phase == PongPhase.Over)
            {
                endTimer += dt;
                if (endTimer >= EndDelaySeconds) FinishGame();
            }
        }

        // Ограничения по времени нет: duration_s матч не обрывает, игра заканчивается сама после победы.
        protected override bool HasTimeLimit { get { return false; } }

        protected override bool ExtendBeyondTime()
        {
            return true;
        }

        protected override IList<ResultEntryData> BuildResult()
        {
            return PongMatchResult.Entries(rules, playerLeft.code, playerRight.code);
        }

        // Таймера на экране нет: времени на матч нет.
        protected override bool DrawsOwnTimer { get { return true; } }

        protected override string FinishedMessage()
        {
            if (rules == null || !rules.Winner.HasValue) return base.FinishedMessage();
            return PongTexts.Result(rules, NameOf(rules.Winner.Value));
        }

        protected override bool ShowsPlayerScreen { get { return displays == null || displays.ShowsPlayers; } }

        protected override string SensorName(string signal)
        {
            if (signal == signalLeft) return TensionLabelLeft;
            return signal == signalRight ? TensionLabelRight : base.SensorName(signal);
        }

        // Счёт на экране игроков: сверху по центру, между двумя половинами. Для зрителей — табло на стене.
        protected override void DrawGame()
        {
            DrawScoreHeader();
            DrawTensionBars();
            DrawMatchStatus();
            DrawMatchIntro();
            DrawSetWon();
        }

        // Под счётом: номер сета и счёт по сетам (только если сетов больше одного), чья подача и «Решающий мяч».
        void DrawMatchStatus()
        {
            if (rules == null || matchIntroLeft > 0f) return;
            if (displays != null && !displays.ShowsPlayers) return;
            Rect area = PlayerArea();
            float s = HudScale(area);
            float y = area.y + 118f * s;
            string status = PongTexts.PlayerStatus(rules, NameOf(Side.Left), NameOf(Side.Right));
            if (status.Length > 0)
                y += DrawStatusLine(area.center.x, y, status, Mathf.RoundToInt(StatusFont * s), Color.white) + 6f * s;
            if (rules.DecidingBall)
                DrawStatusLine(area.center.x, y, PongTexts.DecidingBall, Mathf.RoundToInt(46f * s), new Color(1f, 0.85f, 0.25f));
        }

        static float HudScale(Rect area)
        {
            return PongScoreLayout.HudScale(area.height);
        }

        // Плашка по тексту (строки разделены переносом); возвращает свою высоту.
        float DrawStatusLine(float centre, float y, string text, int fontSize, Color color)
        {
            EnsureCardStyle();
            float width = 0f;
            foreach (string line in text.Split('\n')) width = Mathf.Max(width, NeurotlonHud.TextWidth(line, fontSize));
            float height = fontSize * 1.5f + (LineCount(text) - 1) * fontSize * CardLineSpacing;
            var box = new Rect(centre - width * 0.5f, y, width, height);
            GUI.color = new Color(0f, 0f, 0f, 0.62f);
            GUI.DrawTexture(box, Texture2D.whiteTexture);
            GUI.color = Color.white;
            DrawCardLine(box, text, fontSize, color, 1f);
            return height;
        }

        static int LineCount(string text)
        {
            return text.Split('\n').Length;
        }

        // Карточка начала матча: «МАТЧ НАЧИНАЕТСЯ», формат матча, кто с кем играет и кто подаёт первым. Держится MatchIntroSeconds.
        void DrawMatchIntro()
        {
            if (matchIntroLeft <= 0f || rules == null) return;
            DrawCard(matchIntroLeft, PongTexts.MatchStarts,
                PongTexts.MatchFormat(tuning.SetPoints, tuning.Sets),
                NameOf(Side.Left) + "  против  " + NameOf(Side.Right),
                "Первая подача: " + NameOf(rules.Server));
        }

        // Объявление выигранного сета: держится PongTuning.SetPause, потом начинается следующий.
        void DrawSetWon()
        {
            if (rules == null || rules.Phase != PongPhase.SetPause) return;
            DrawCard(rules.SetPauseTimeLeft, PongTexts.SetPlayed(rules.SetNumber),
                "Сет выиграл: " + NameOf(rules.LastSetWinner.Value),
                "Очки в сете " + PongScoreLayout.Text(rules.ScoreLeft, rules.ScoreRight) + "\n" + PongTexts.SetsScore(rules),
                "Дальше сет " + (rules.SetNumber + 1));
        }

        // Крупная карточка по центру экрана игроков: заголовок и три строки; в конце (secondsLeft) гаснет.
        // Строка с переносами раздвигает карточку: следующие строки и полоса растут на лишние строки.
        void DrawCard(float secondsLeft, string title, string first, string second, string third)
        {
            if (displays != null && !displays.ShowsPlayers) return;
            EnsureCardStyle();
            Rect area = PlayerArea();
            float s = Mathf.Clamp(area.height / 1080f, 0.5f, 2.5f);
            float alpha = Mathf.Clamp01(secondsLeft / 0.4f);
            float firstExtra = (LineCount(first) - 1) * 44f * CardLineSpacing * s;
            float secondExtra = (LineCount(second) - 1) * 44f * CardLineSpacing * s;
            float baseHeight = area.height * 0.34f;
            var band = new Rect(area.x, area.y + area.height * 0.30f, area.width, baseHeight + firstExtra + secondExtra);
            GUI.color = new Color(0f, 0f, 0f, 0.62f * alpha);
            GUI.DrawTexture(band, Texture2D.whiteTexture);
            GUI.color = Color.white;
            DrawCardLine(new Rect(area.x, band.y + baseHeight * 0.04f, area.width, 120f * s), title, Mathf.RoundToInt(100f * s), Color.white, alpha);
            DrawCardLine(new Rect(area.x, band.y + baseHeight * 0.36f, area.width, 56f * s + firstExtra), first, Mathf.RoundToInt(44f * s), Color.white, alpha);
            DrawCardLine(new Rect(area.x, band.y + baseHeight * 0.56f + firstExtra, area.width, 56f * s + secondExtra), second, Mathf.RoundToInt(44f * s), new Color(1f, 0.95f, 0.7f), alpha);
            DrawCardLine(new Rect(area.x, band.y + baseHeight * 0.76f + firstExtra + secondExtra, area.width, 50f * s), third, Mathf.RoundToInt(36f * s), new Color(0.75f, 0.9f, 1f), alpha);
        }

        void EnsureCardStyle()
        {
            if (cardStyle == null)
                cardStyle = new GUIStyle(GUI.skin.label) { fontStyle = FontStyle.Bold, alignment = TextAnchor.MiddleCenter, wordWrap = false, clipping = TextClipping.Overflow };
        }

        void DrawCardLine(Rect rect, string text, int fontSize, Color color, float alpha)
        {
            cardStyle.fontSize = fontSize;
            color.a = alpha;
            cardStyle.normal.textColor = color;
            OutlinedLabel(rect, text, cardStyle);
        }

        Rect PlayerArea()
        {
            return displays != null ? displays.PlayerViewArea : new Rect(0f, 0f, Screen.width, Screen.height);
        }

        // Верх экрана игроков: разделитель половин, цветные метки, имена и счёт. Общий для матча и обучения.
        void DrawScoreHeader()
        {
            // очки не считаются: в пробе вместо счёта подпись, в обучении её уже показывает счётчик шагов кита
            bool practice = CurrentStage == Stage.Tutorial || CurrentStage == Stage.Trial;
            if (displays != null && !displays.ShowsPlayers) return;     // в виде «только зрители» подсказок игроков нет
            if (hudName == null)
            {
                hudName = new GUIStyle(GUI.skin.label) { fontStyle = FontStyle.Bold, wordWrap = false, clipping = TextClipping.Overflow };
                hudScore = new GUIStyle(GUI.skin.label) { fontStyle = FontStyle.Bold, alignment = TextAnchor.UpperCenter };
                NeurotlonHud.SingleLine(hudScore);
            }
            Rect area = PlayerArea();
            float cx = area.x + area.width * 0.5f;
            // разделитель двух половин и цветные метки игроков (красный слева, синий справа)
            GUI.color = new Color(0.02f, 0.03f, 0.06f, 1f);
            GUI.DrawTexture(new Rect(cx - 3f, area.y, 6f, area.height), Texture2D.whiteTexture);
            GUI.color = new Color(0.85f, 0.10f, 0.10f, 1f);
            GUI.DrawTexture(new Rect(area.x, area.y, area.width * 0.5f - 3f, 8f), Texture2D.whiteTexture);
            GUI.color = new Color(0.12f, 0.38f, 0.90f, 1f);
            GUI.DrawTexture(new Rect(cx + 3f, area.y, area.width * 0.5f - 3f, 8f), Texture2D.whiteTexture);
            GUI.color = Color.white;
            hudName.normal.textColor = Color.white;
            hudScore.normal.textColor = Color.white;
            // счёт по ширине текста строго по центру; имена отодвинуты на половину его ширины и запас
            float s = HudScale(area);
            string score = CurrentStage == Stage.Tutorial ? "" : practice ? NoScoreLabel : PongScoreLayout.Text(ShownScoreLeft, ShownScoreRight);
            float fontSize = (practice ? PongScoreLayout.PracticeFontSize : PongScoreLayout.FontSize) * s;
            float scoreWidth = NeurotlonHud.TextWidth(score, fontSize);
            float offset = PongScoreLayout.NameOffset(score, fontSize);
            float nameWidth = PongScoreLayout.NameWidth(area.width, offset);
            float nameTop = area.y + (PongScoreLayout.NameRowCentre - 42f) * s;
            DrawName(new Rect(cx - offset - nameWidth, nameTop, nameWidth, 84f * s), NameOf(Side.Left), TextAnchor.MiddleRight, s);
            DrawName(new Rect(cx + offset, nameTop, nameWidth, 84f * s), NameOf(Side.Right), TextAnchor.MiddleLeft, s);
            hudScore.fontSize = Mathf.RoundToInt(fontSize);
            GUI.Label(new Rect(cx - scoreWidth * 0.5f, area.y + (practice ? 26f : 10f) * s, scoreWidth, 110f * s), score, hudScore);
        }

        // Имя целиком: длинное в две строки по словам или мельче.
        void DrawName(Rect rect, string name, TextAnchor anchor, float s)
        {
            hudName.alignment = anchor;
            hudName.fontSize = Mathf.RoundToInt(NameFont * s);
            string text;
            int size;
            NeurotlonHud.FitNameStyle(hudName, name, rect.width, out text, out size);
            hudName.fontSize = size;
            GUI.Label(rect, text, hudName);
        }

        // Шкалы напряжения в верхних внешних углах на уровне имён: у левого игрока слева (красная), у правого справа
        // (синяя), обе заполняются к центру. Игрок сам решает, смотреть ли на шкалу.
        void DrawTensionBars()
        {
            if (displays != null && !displays.ShowsPlayers) return;
            Rect area = PlayerArea();
            float s = HudScale(area);
            float barH = 30f * s;
            const float margin = PongScoreLayout.BarMargin;
            float barW = PongScoreLayout.TensionBarWidth(area.width);
            float top = area.y + PongScoreLayout.NameRowCentre * s - barH * 0.5f;      // по середине строки имён
            DrawTensionBar(new Rect(area.x + margin, top, barW, barH), TensionLabelLeft, levelLeft, new Color(0.85f, 0.10f, 0.10f), false);
            DrawTensionBar(new Rect(area.xMax - margin - barW, top, barW, barH), TensionLabelRight, levelRight, new Color(0.12f, 0.38f, 0.90f), true);
        }

        // fromRight: шкала растёт справа налево (у правого игрока), иначе слева направо.
        void DrawTensionBar(Rect bar, string label, float value, Color fill, bool fromRight)
        {
            if (tensionStyle == null)
                tensionStyle = new GUIStyle(GUI.skin.label) { fontStyle = FontStyle.Bold, alignment = TextAnchor.UpperCenter, wordWrap = false, clipping = TextClipping.Overflow };
            float s = HudScale(PlayerArea());
            tensionStyle.fontSize = Mathf.RoundToInt(SensorFont * s);
            tensionStyle.normal.textColor = Color.white;
            const float edge = 3f;
            GUI.color = new Color(0f, 0f, 0f, 0.65f);
            GUI.DrawTexture(new Rect(bar.x - edge, bar.y - edge, bar.width + 2f * edge, bar.height + 2f * edge), Texture2D.whiteTexture);
            GUI.color = new Color(0.12f, 0.14f, 0.20f, 1f);
            GUI.DrawTexture(bar, Texture2D.whiteTexture);
            float filled = bar.width * Mathf.Clamp01(value);
            GUI.color = fill;
            GUI.DrawTexture(new Rect(fromRight ? bar.xMax - filled : bar.x, bar.y, filled, bar.height), Texture2D.whiteTexture);
            GUI.color = Color.white;
            OutlinedLabel(new Rect(bar.x, bar.yMax + 4f * s, bar.width, 32f * s), label, tensionStyle);
        }

        // --- внутреннее ---

        // Счёт для показа: --debug-score подменяет только экран, в BuildResult идут настоящие очки правил.
        int ShownScoreLeft { get { return hasDebugScore ? debugScoreLeft : rules != null && !practiceRules ? rules.ScoreLeft : 0; } }
        int ShownScoreRight { get { return hasDebugScore ? debugScoreRight : rules != null && !practiceRules ? rules.ScoreRight : 0; } }

        // Цифры на табло: в обучении и пробе, в том числе на паузе во время них, вместо счёта прочерк.
        string BoardScore(Side side)
        {
            if (practiceRules && !hasDebugScore) return "–";
            // после матча из нескольких сетов крупные цифры: счёт по сетам
            if (CurrentStage == Stage.Finished && !Aborted && rules != null && tuning.Sets > 1) return rules.SetsOf(side).ToString();
            return (side == Side.Left ? ShownScoreLeft : ShownScoreRight).ToString();
        }

        void ResolvePlayers()
        {
            playerLeft = Launch.BySide(NeurotlonProtocol.SideLeft);
            playerRight = Launch.BySide(NeurotlonProtocol.SideRight);
            signalLeft = Launch.SignalOf(playerLeft);
            signalRight = Launch.SignalOf(playerRight);
        }

        static string NameOf(LaunchParticipant p)
        {
            if (p == null) return "";
            return string.IsNullOrEmpty(p.display_name) ? p.code : p.display_name;
        }

        string NameOf(Side side)
        {
            return NameOf(side == Side.Left ? playerLeft : playerRight);
        }

        // Крупный мяч поднят на разницу радиусов, чтобы не проваливаться в стол на отскоке.
        float BallLift()
        {
            return tuning.BallRadius * (BallVisualScale - 1f);
        }

        float BallRadius()
        {
            return tuning.BallRadius;
        }

        string Caption()
        {
            switch (CurrentStage)
            {
                case Stage.Connecting: return "ПОДКЛЮЧЕНИЕ";
                case Stage.Tutorial: return NeurotlonTexts.Learning.ToUpperInvariant();
                case Stage.Trial: return NeurotlonTexts.Practice.ToUpperInvariant();
                case Stage.Countdown: return PongTexts.CountdownCaption(CountdownLeft);
                case Stage.SensorLost: return "ПАУЗА";
                case Stage.ConfirmAbort: return "ПАУЗА";
                case Stage.Finished: return PongTexts.FinalCaption(Aborted, rules != null && rules.Winner.HasValue ? NameOf(rules.Winner.Value) : null);
            }
            return rules == null ? "" : PongTexts.Caption(rules, matchIntroLeft > 0f);
        }

        string Hint()
        {
            switch (CurrentStage)
            {
                case Stage.SensorLost: return PongTexts.SensorLostHint(LostSensorNames());
                case Stage.ConfirmAbort: return NeurotlonTexts.ConfirmAbortTitle;
                case Stage.Finished:
                    if (Aborted) return NeurotlonTexts.CallVolunteer;
                    return rules != null && tuning.Sets > 1 ? PongTexts.SetsScore(rules) : "";
            }
            if (rules == null || CurrentStage != Stage.Playing) return "";
            return PongTexts.Hint(rules, matchIntroLeft > 0f, NameOf(Side.Left), NameOf(Side.Right));
        }

        // Насколько ракетка отводится в замах: чем ближе летящий к ней мяч, тем сильнее (0…1). Это реакция на игру, не на ЭМГ.
        float Anticipation(Side side)
        {
            if (rules == null) return 0f;
            if (rules.Phase == PongPhase.Serving)
            {
                // подающий готовится: к удару ракетка понемногу отводится в замах
                if (rules.Server != side) return 0f;
                return Mathf.Clamp01(0.3f + 0.7f * (1f - rules.ServeTimeLeft / tuning.ServeDelay));
            }
            if (rules.Phase != PongPhase.Rally) return 0f;
            bool incoming = side == Side.Left ? rules.VelX < 0f : rules.VelX > 0f;
            if (!incoming) return 0f;
            float plane = tuning.PaddleX - tuning.PaddleFaceInset;
            return Mathf.Clamp01(1f - (plane - Mathf.Abs(rules.BallX)) / 0.55f);
        }

        // Где мяч пересечёт линию ракетки относительно неё: +1 справа от игрока (форхенд), -1 слева (бэкхенд).
        float Lateral(Side side, float paddleZ)
        {
            if (rules == null || rules.Phase != PongPhase.Rally) return 0f;
            bool incoming = side == Side.Left ? rules.VelX < 0f : rules.VelX > 0f;
            if (!incoming) return 0f;
            float plane = tuning.PaddleX - tuning.PaddleFaceInset;
            float secondsToPlane = Mathf.Max(0f, plane - Mathf.Abs(rules.BallX)) / Mathf.Max(0.1f, Mathf.Abs(rules.VelX));
            float arrivalZ = Mathf.Clamp(rules.BallZ + rules.VelZ * secondsToPlane, -tuning.HalfWidth, tuning.HalfWidth);
            return Mathf.Clamp((arrivalZ - paddleZ) * PongRules.RightSign(side) / (tuning.HitHalfHeight * 1.6f), -1f, 1f);
        }

        // Ход удара ракетки от 0 до 1. Контакт с мячом приходится ровно на отбитие: ракетка начинает бить за
        // ContactFraction * HitPulseSeconds секунд до него, а после отбития доигрывает выход вперёд и возврат.
        float Swing(Side side, float pulseRemaining)
        {
            if (pulseRemaining > 0f) return 1f - pulseRemaining / HitPulseSeconds;
            if (rules == null) return 0f;
            float preSeconds = PaddleAnimator.ContactFraction * HitPulseSeconds;
            float secondsToContact = -1f;
            if (rules.Phase == PongPhase.Serving && rules.Server == side)
            {
                secondsToContact = rules.ServeTimeLeft;
            }
            else if (rules.Phase == PongPhase.Rally && (side == Side.Left ? rules.VelX < 0f : rules.VelX > 0f))
            {
                float plane = tuning.PaddleX - tuning.PaddleFaceInset;
                secondsToContact = Mathf.Max(0f, plane - Mathf.Abs(rules.BallX)) / Mathf.Max(0.1f, Mathf.Abs(rules.VelX));
            }
            if (secondsToContact >= 0f && secondsToContact < preSeconds)
                return PaddleAnimator.ContactFraction * (1f - secondsToContact / preSeconds);
            return 0f;
        }

        void OnRulesEvent(PongEvent e)
        {
            if (sounds != null) sounds.Play(e.Kind);
            if (e.Kind == PongEventKind.PaddleHit)
            {
                // удар уже идёт с момента контакта (ContactFraction), поэтому остаток длительности короче
                float remaining = HitPulseSeconds * (1f - PaddleAnimator.ContactFraction);
                if (e.Side == Side.Left) pulseLeft = remaining; else pulseRight = remaining;
            }
        }

        void PlaceObjects(float dt = 0f)
        {
            float paddleY = tableTop + PaddleCenterHeight;
            float now = Time.unscaledTime;
            var leftPosition = new Vector3(-tuning.PaddleX, paddleY, zLeft);
            var rightPosition = new Vector3(tuning.PaddleX, paddleY, zRight);
            float anticipationLeft = Anticipation(Side.Left), anticipationRight = Anticipation(Side.Right);
            float lateralLeft = Lateral(Side.Left, zLeft), lateralRight = Lateral(Side.Right, zRight);
            float swingLeft = Swing(Side.Left, pulseLeft), swingRight = Swing(Side.Right, pulseRight);
            animLeft.Apply(paddleLeft, leftPosition, anticipationLeft, lateralLeft, swingLeft, now, dt);
            animRight.Apply(paddleRight, rightPosition, anticipationRight, lateralRight, swingRight, now, dt);
            // у каждой камеры своя копия ракетки: поза и анимация подобраны под её ракурс
            if (paddleLeftFpv != null) animLeftFpv.Apply(paddleLeftFpv, leftPosition, anticipationLeft, lateralLeft, swingLeft, now, dt);
            if (paddleRightFpv != null) animRightFpv.Apply(paddleRightFpv, rightPosition, anticipationRight, lateralRight, swingRight, now, dt);
            if (rules == null)
            {
                ball.position = new Vector3(-(tuning.PaddleX - tuning.PaddleFaceInset - 0.02f), ballY + BallLift(), zLeft);
                return;
            }
            float x = rules.BallX;
            float baseY = tableTop + tuning.BallRadius + BallArcHeight;       // на высоте ракеток
            bool flyingPast = (rules.Phase == PongPhase.PointPause || rules.Phase == PongPhase.SetPause || rules.Phase == PongPhase.Over)
                && Mathf.Abs(x) > tuning.HalfLength;
            if (rules.Phase == PongPhase.Serving)
            {
                // подача: мяч подбрасывается над ракеткой и к моменту удара возвращается на её высоту
                float p = Mathf.Clamp01(1f - rules.ServeTimeLeft / tuning.ServeDelay);
                ballY = baseY + ServeTossHeight * Mathf.Sin(p * Mathf.PI);
            }
            else if (!flyingPast)
            {
                // дуга с отскоками от стола; у краёв стола мяч на высоте ракеток, а не падает
                float t = Mathf.Clamp01((x + tuning.HalfLength) / (2f * tuning.HalfLength));
                float arc = Mathf.Cos(2f * Mathf.PI * t);
                ballY = tableTop + tuning.BallRadius + BallArcHeight * Mathf.Abs(arc);
                if (rules.Phase == PongPhase.Rally && Mathf.Abs(x) <= tuning.HalfLength && arc * previousArcSign < 0f && sounds != null) sounds.PlayTableBounce();
                previousArcSign = arc >= 0f ? 1f : -1f;
            }
            else
            {
                ballY = Mathf.MoveTowards(ballY, FloorBallHeight, 2.5f * dt);     // мяч пролетел мимо и падает
            }
            // на подаче мяч над ракеткой подающего, в том числе пока правила стоят
            float z = rules.Phase == PongPhase.Serving ? (rules.Server == Side.Left ? zLeft : zRight) : rules.BallZ;
            ball.position = new Vector3(x, ballY + BallLift(), z);
        }
    }
}
