using System;

namespace Neurotlon.Games.Football
{
    public enum FootballElement { Snake, Gates }

    // Все числа футбола в одном месте. Два элемента: змейка (балл за каждый конус) и ворота (балл за гол).
    // Длины в метрах мира поля (Y вдоль поля вперёд, X вправо), скорости в м/с, время в секундах.
    public sealed class FootballTuning
    {
        public float SnakeSeconds = NeurotlonProtocol.FootballElementLimitDefaultSeconds;   // лимит змейки (launch.rules.element_limit_s)
        public float GateSeconds = NeurotlonProtocol.FootballElementLimitDefaultSeconds;    // лимит ворот (оттуда же)

        // --- змейка ---
        public float[] ConeY = { -6.5f, -4.3f, -2.1f, 0.1f, 2.3f };       // конусы в одну линию по X = 0
        public float StartY = -10f;
        public float FinishPastLastCone = 1.6f;
        public float FreeTrackLength = 21f;                // длина пути без конусов (обучение рулению): дольше шага обучения
        public float ForwardSpeed = 1.0f;                  // мяч катится вперёд с постоянной скоростью
        public float TouchRadius = 0.28f;                  // ближе к оси конуса: конус сбит
        public float LateralMax = 1.4f;                    // край коридора по X
        public float SteerSpeed = 1.2f;                    // два датчика: скорость в сторону при полном напряжении
        public float SteerDeadZone = 0.10f;                // два датчика: напряжение ниже этого не рулит
        public float SteerResponseSeconds = 0.25f;         // один датчик: насколько быстро мяч идёт за уровнем

        // --- удар ---
        public float MinForce = NeurotlonProtocol.ReachForceDefault;   // launch.rules.reach_force: слабее мяч не докатывается
        public float StrikeOnLevel = NeurotlonStrike.DefaultOnLevel;     // мост без burst: рывок считается по уровню
        public float StrikeOffLevel = NeurotlonStrike.DefaultOffLevel;
        public float StrikeTimeoutSeconds = NeurotlonBridgeStrikeSource.DefaultStrikeTimeoutSeconds;   // сколько ждать strike
        public float MinShotSpeed = 3.5f;                  // скорость мяча на пороге силы
        public float MaxShotSpeed = 9f;                    // и при максимальной силе
        public float WeakRollSeconds = 1.2f;               // сколько катится слабый удар
        public float WeakStopGap = 0.35f;                  // слабый удар встаёт не ближе этого к манекену
        public float ShotDistance = FootballLayout.GoalMouth.x - FootballLayout.GateBall.x - FootballLayout.GoalLineGap;

        // --- завершение ---
        public float OutroSeconds = 2.8f;                  // после ворот: крупно исход последнего удара, потом итог
        public float OutroShotSeconds = 1.4f;              // сколько из них стоит исход удара
        public float CoastDecay = 0.9f;                    // 1/с: как быстро успокаивается мяч после змейки

        // --- ворота ---
        public int Balls = NeurotlonProtocol.FootballGoalBallsDefault;    // launch.rules.goal_balls
        public float AttemptPauseSeconds = 1.6f;           // пауза между ударами: мяч возвращается на отметку
        public float BallRadius = FootballLayout.BallRadius;
        public float GoalHalfWidth = 1.2f;
        public float GoalHeight = 1.4f;
        public float GoalDepthBottom = 1.0f;
        public float GoalDepthTop = 0.55f;

        // --- манекен-вратарь ---
        public bool KeeperEnabled = true;                  // выключается только в шаге обучения «удар»
        public float KeeperAhead = 0.4f;                   // на сколько штанга вынесена перед линией ворот
        public float KeeperWidth = 0.72f;                  // не шире MaxKeeperShare ворот
        public float KeeperHeight = 1.15f;
        public float KeeperSpeed = 0.75f;
        public float KeeperAmplitude = 0.84f;              // отклонение от середины ворот в каждую сторону
        public const float MaxKeeperShare = 0.4f;

        // рывки манекена (только в зачёте): пауза обычного хода, плавный разгон, удержание и плавное торможение
        public float KeeperBurstSpeedMin = 2f;           // во сколько раз быстрее KeeperSpeed
        public float KeeperBurstSpeedMax = 3f;
        public float KeeperBurstHoldMin = 0.3f;            // сколько держится быстрый ход, с
        public float KeeperBurstHoldMax = 0.8f;
        public float KeeperBurstPauseMin = 0.8f;             // обычный ход от конца рывка до следующего, с
        public float KeeperBurstPauseMax = 2f;
        public float KeeperFirstBurstBy = 1.5f;            // первый рывок не позже этого от начала прицеливания, с
        public float KeeperBurstRampMin = 0.08f;            // разгон и торможение, с
        public float KeeperBurstRampMax = 0.15f;

        public const float TutorialElementSeconds = 150f;  // в песочнице обучения элемент не кончается раньше шага

        public float EffectiveKeeperWidth { get { return Math.Min(KeeperWidth, MaxKeeperShare * 2f * GoalHalfWidth); } }

        // Манекен не выезжает за стойки.
        public float EffectiveKeeperAmplitude { get { return Math.Max(0f, Math.Min(KeeperAmplitude, GoalHalfWidth - EffectiveKeeperWidth * 0.5f)); } }

        // Путь центра мяча от отметки до плоскости щита манекена.
        public float KeeperPlaneDistance
        {
            get { return FootballLayout.GoalMouth.x - KeeperAhead - FootballLayout.GateBall.x; }
        }

        // Путь центра мяча от отметки до касания щита.
        public float KeeperDistance
        {
            get { return KeeperPlaneDistance - BallRadius - KeeperShape.Thickness * 0.5f; }
        }

        // Копия для песочницы обучения: первые coneCount конусов, balls мячей, с манекеном или без.
        public FootballTuning CopyForTutorial(int coneCount, int balls, bool keeper)
        {
            var copy = (FootballTuning)MemberwiseClone();
            var cones = new float[Math.Max(0, Math.Min(coneCount, ConeY.Length))];
            Array.Copy(ConeY, cones, cones.Length);
            copy.ConeY = cones;
            copy.Balls = balls;
            copy.KeeperEnabled = keeper;
            copy.SnakeSeconds = Math.Max(SnakeSeconds, TutorialElementSeconds);
            copy.GateSeconds = Math.Max(GateSeconds, TutorialElementSeconds);
            return copy;
        }

        // Высота верха сетки на расстоянии depth от передней рамы (м) или −1, если это перед воротами.
        public float NetTopHeight(float depth)
        {
            if (depth < 0f) return -1f;
            if (depth <= GoalDepthTop) return GoalHeight;
            if (depth >= GoalDepthBottom) return 0f;
            return GoalHeight * (1f - (depth - GoalDepthTop) / (GoalDepthBottom - GoalDepthTop));
        }

        // Глубина задней стенки сетки на высоте y: вверху ближе к проёму, внизу дальше.
        public float NetBackDepth(float y)
        {
            float k = Math.Max(0f, Math.Min(1f, y / GoalHeight));
            return GoalDepthBottom + (GoalDepthTop - GoalDepthBottom) * k;
        }
    }
}
