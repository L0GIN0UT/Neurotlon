using System;
using System.Collections.Generic;
using Neurotlon;

namespace Neurotlon.Games.Pong
{
    public enum Side { Left = 0, Right = 1 }

    public enum PongPhase { Serving, Rally, PointPause, SetPause, Over }

    public enum PongEventKind { Serve, PaddleHit, WallBounce, Point, DecidingBall, SetWon, GameOver }

    public struct PongEvent
    {
        public readonly PongEventKind Kind;
        public readonly Side Side;

        public PongEvent(PongEventKind kind, Side side)
        {
            Kind = kind;
            Side = side;
        }
    }

    // Настройки по умолчанию, все числа понга в одном месте. Единицы: метры и секунды; ось X вдоль стола, Z поперёк.
    public sealed class PongTuning
    {
        public float HalfLength = 1.37f;          // половина длины стола
        public float HalfWidth = 0.7625f;         // половина ширины стола
        public float PaddleX = 1.55f;             // где стоят ракетки по X
        public float PaddleRange = 0.62f;         // ход ракетки по Z: от -PaddleRange до +PaddleRange
        // Зона отбития — вся ракетка, как её видит игрок: от центра лопасти до края лопасти в сторону «вправо» для игрока
        // и до конца ручки в сторону «влево» (ракетка повёрнута в своей плоскости); плюс радиус мяча.
        public float HitReachRight = 0.15f;       // до края лопасти (~0,13 м) и мяч
        public float HitReachLeft = 0.29f;        // до конца ручки (~0,27 м) и мяч
        public float HitHalfHeight = 0.14f;       // масштаб угла отскока: у края лопасти мяч уходит под максимальным углом
        public float BallRadius = 0.02f;
        // Мяч разворачивается на поверхности лопасти: ракетка в момент контакта выдвинута вперёд на 0,12 м, толщина лопасти
        // ~2,4 см и радиус мяча 2 см: 0,12 + 0,012 + 0,02 = 0,152 м от центра ракетки.
        public float PaddleFaceInset = 0.17f;     // +1,5 см запаса на наклон лопасти
        public float StartSpeed = 1.7f;
        public float SpeedStep = 0.12f;           // прибавка скорости за каждое отбитие
        public float MaxSpeed = 3.4f;             // предел в обычном розыгрыше
        // Затянувшийся розыгрыш (много отбитий или долго): скорость медленно растёт выше предела, чтобы он точно закончился.
        public int LongRallyHits = 20;
        public float LongRallySeconds = 25f;
        public float LongRallyAcceleration = 0.15f; // прибавка, м/с за каждую секунду затянувшегося розыгрыша
        public float MaxAngleDegrees = 50f;       // максимальный угол отскока от края ракетки
        public float ServeDelay = 0.75f;
        public float PointPause = 1.3f;
        public float SetPause = 3f;               // объявление выигранного сета
        public int SetPoints = NeurotlonProtocol.PongPointsToWinDefault;   // сет до стольких очков (нечётное), см. PongMatchArgs
        public int Sets = NeurotlonProtocol.PongSetsDefault;               // сетов в матче (нечётное), матч идёт до большинства
        public int ServesPerTurn = 2;             // внутри сета подача меняется через каждые 2 очка
        public const int PracticeSetPoints = 9999; // в обучении и пробе сет не заканчивается

        public int SetsToWin { get { return Sets / 2 + 1; } }

        // Копия настроек для песочницы обучения и пробы: свои числа, настоящие не меняются.
        public PongTuning Practice()
        {
            var copy = (PongTuning)MemberwiseClone();
            copy.SetPoints = PracticeSetPoints;
            copy.Sets = 1;
            return copy;
        }
    }

    // Правила и физика понга без Unity: тестируется отдельно.
    // Сет идёт до SetPoints очков: при (N-1):(N-1) следующий розыгрыш решающий. Матч из Sets сетов заканчивается,
    // как только у участника большинство. Ограничения по времени нет.
    public sealed class PongRules
    {
        const float Deg2Rad = (float)(Math.PI / 180.0);

        readonly PongTuning t;
        readonly Func<float> random01;
        readonly Side firstServer;
        float phaseTimer;
        float rallySeconds;
        float extraSpeed;            // прибавка сверх обычной скорости в затянувшемся розыгрыше
        int hits;
        readonly List<int[]> setScores = new List<int[]>();     // сыгранные сеты: {левый, правый}

        public event Action<PongEvent> Raised;

        public int ScoreLeft { get; private set; }          // очки текущего (или только что сыгранного) сета
        public int ScoreRight { get; private set; }
        public int SetsLeft { get; private set; }           // выигранные сеты
        public int SetsRight { get; private set; }
        public int TotalLeft { get; private set; }          // очки за весь матч
        public int TotalRight { get; private set; }
        public int SetNumber { get; private set; }          // с 1; во время SetPause это только что сыгранный сет
        public Side? LastSetWinner { get; private set; }
        public int SetsPlayed { get { return setScores.Count; } }

        // Счёт сыгранного сета (index с 0) глазами стороны: {свои очки, очки соперника}.
        public int[] SetScore(int index, Side side)
        {
            return new[] { setScores[index][(int)side], setScores[index][(int)Other(side)] };
        }
        public float BallX { get; private set; }
        public float BallZ { get; private set; }
        public float VelX { get; private set; }
        public float VelZ { get; private set; }
        public PongPhase Phase { get; private set; }
        public Side Server { get; private set; }
        public Side? Winner { get; private set; }
        public PongTuning Tuning { get { return t; } }
        // Сколько секунд осталось до удара подающего (0 вне подачи): по нему рисуется подброс мяча и замах.
        public float ServeTimeLeft { get { return Phase == PongPhase.Serving ? Math.Max(0f, phaseTimer) : 0f; } }

        // Следующий розыгрыш выигрывает сет у любого из двоих.
        public bool DecidingBall
        {
            get
            {
                if (Phase == PongPhase.Over || Phase == PongPhase.SetPause) return false;
                return ScoreLeft == t.SetPoints - 1 && ScoreRight == t.SetPoints - 1;
            }
        }

        public float SetPauseTimeLeft { get { return Phase == PongPhase.SetPause ? Math.Max(0f, phaseTimer) : 0f; } }

        // random01: источник случайных чисел [0, 1); в тестах подставляется.
        public PongRules(PongTuning tuning, Func<float> random01, Side firstServer = Side.Left)
        {
            t = tuning;
            this.random01 = random01;
            this.firstServer = firstServer;
            SetNumber = 1;
            BeginServe();
        }

        public int ScoreOf(Side side)
        {
            return side == Side.Left ? ScoreLeft : ScoreRight;
        }

        public int SetsOf(Side side)
        {
            return side == Side.Left ? SetsLeft : SetsRight;
        }

        public int TotalOf(Side side)
        {
            return side == Side.Left ? TotalLeft : TotalRight;
        }

        // Куда по Z смотрит «вправо» игрока: игрок слева смотрит вдоль +X, вправо у него -Z; у игрока справа наоборот.
        public static float RightSign(Side side)
        {
            return side == Side.Left ? -1f : 1f;
        }

        // Положение ракетки по сигналу 0…1: расслабление у левого края стола игрока, максимум напряжения у правого.
        public static float PaddleZ(Side side, float signal, float range)
        {
            return (signal - 0.5f) * 2f * range * RightSign(side);
        }

        public static Side Other(Side side)
        {
            return side == Side.Left ? Side.Right : Side.Left;
        }

        // dt — секунды; leftZ / rightZ — положение ракеток по Z.
        public void Step(float dt, float leftZ, float rightZ)
        {
            switch (Phase)
            {
                case PongPhase.Serving:
                    BallZ = Server == Side.Left ? leftZ : rightZ;
                    phaseTimer -= dt;
                    if (phaseTimer <= 0f) Launch();
                    break;
                case PongPhase.Rally:
                    StepRally(dt, leftZ, rightZ);
                    break;
                case PongPhase.PointPause:
                    Move(dt);
                    phaseTimer -= dt;
                    if (phaseTimer <= 0f) BeginServe();
                    break;
                case PongPhase.SetPause:
                    Move(dt);
                    phaseTimer -= dt;
                    if (phaseTimer <= 0f) BeginNextSet();
                    break;
                case PongPhase.Over:
                    Move(dt);
                    break;
            }
        }

        // Переход: объявление сета или конец матча. Ракетки в это время стоят.
        public bool BetweenSets { get { return Phase == PongPhase.SetPause || Phase == PongPhase.Over; } }

        // Кадр без управления: ни подачи, ни полёта в розыгрыше. Идёт только то, что от ракеток не зависит: мяч после очка
        // долетает, паузы после очка и сета отсчитываются.
        public void StepIdle(float dt)
        {
            if (Phase == PongPhase.PointPause || Phase == PongPhase.SetPause || Phase == PongPhase.Over) Step(dt, 0f, 0f);
        }

        // --- внутреннее ---

        void StepRally(float dt, float leftZ, float rightZ)
        {
            rallySeconds += dt;
            if (hits >= t.LongRallyHits || rallySeconds >= t.LongRallySeconds)
            {
                extraSpeed += dt * t.LongRallyAcceleration;
                Rescale(Speed());
            }
            Move(dt);
            float limit = t.HalfWidth - t.BallRadius;
            if (BallZ > limit)
            {
                BallZ = limit;
                VelZ = -VelZ;
                Raise(PongEventKind.WallBounce, VelX > 0 ? Side.Right : Side.Left);
            }
            else if (BallZ < -limit)
            {
                BallZ = -limit;
                VelZ = -VelZ;
                Raise(PongEventKind.WallBounce, VelX > 0 ? Side.Right : Side.Left);
            }
            float plane = t.PaddleX - t.PaddleFaceInset;
            if (VelX > 0f && BallX >= plane) ResolvePaddle(Side.Right, rightZ, plane);
            else if (VelX < 0f && BallX <= -plane) ResolvePaddle(Side.Left, leftZ, -plane);
        }

        void ResolvePaddle(Side side, float paddleZ, float planeX)
        {
            float along = (BallZ - paddleZ) * RightSign(side);
            if (along > t.HitReachRight || along < -t.HitReachLeft)
            {
                Award(Other(side));
                return;
            }
            hits++;
            float offset = (BallZ - paddleZ) / t.HitHalfHeight;
            float angle = Clamp(offset, -1f, 1f) * t.MaxAngleDegrees * Deg2Rad;
            float speed = Speed();
            float dir = side == Side.Right ? -1f : 1f;
            VelX = dir * speed * (float)Math.Cos(angle);
            VelZ = speed * (float)Math.Sin(angle);
            BallX = planeX;
            Raise(PongEventKind.PaddleHit, side);
        }

        void Award(Side scorer)
        {
            if (scorer == Side.Left) { ScoreLeft++; TotalLeft++; }
            else { ScoreRight++; TotalRight++; }
            Raise(PongEventKind.Point, scorer);
            if (ScoreOf(scorer) >= t.SetPoints)
            {
                WinSet(scorer);
                return;
            }
            Phase = PongPhase.PointPause;
            phaseTimer = t.PointPause;
        }

        void WinSet(Side winner)
        {
            if (winner == Side.Left) SetsLeft++; else SetsRight++;
            setScores.Add(new[] { ScoreLeft, ScoreRight });
            LastSetWinner = winner;
            if (SetsOf(winner) >= t.SetsToWin)
            {
                End(winner);
                return;
            }
            Phase = PongPhase.SetPause;
            phaseTimer = t.SetPause;
            Raise(PongEventKind.SetWon, winner);
        }

        void BeginNextSet()
        {
            ScoreLeft = 0;
            ScoreRight = 0;
            SetNumber++;
            BeginServe();
        }

        void End(Side winner)
        {
            Phase = PongPhase.Over;
            Winner = winner;
            Raise(PongEventKind.GameOver, winner);
        }

        void BeginServe()
        {
            Phase = PongPhase.Serving;
            phaseTimer = t.ServeDelay;
            hits = 0;
            rallySeconds = 0f;
            extraSpeed = 0f;
            VelX = 0f;
            VelZ = 0f;
            // каждый следующий сет начинает другой игрок
            Side opener = SetNumber % 2 == 1 ? firstServer : Other(firstServer);
            int turn = ((ScoreLeft + ScoreRight) / t.ServesPerTurn) % 2;
            Server = turn == 0 ? opener : Other(opener);
            BallX = (Server == Side.Left ? -1f : 1f) * (t.PaddleX - t.PaddleFaceInset - 0.02f);
            Raise(PongEventKind.Serve, Server);
            if (DecidingBall) Raise(PongEventKind.DecidingBall, Server);
        }

        void Launch()
        {
            float angle = (random01() * 2f - 1f) * 15f * Deg2Rad;
            float speed = Speed();
            float dir = Server == Side.Left ? 1f : -1f;
            VelX = dir * speed * (float)Math.Cos(angle);
            VelZ = speed * (float)Math.Sin(angle);
            Phase = PongPhase.Rally;
            Raise(PongEventKind.PaddleHit, Server);     // подача — тоже удар ракеткой
        }

        float Speed()
        {
            return Math.Min(t.StartSpeed + hits * t.SpeedStep, t.MaxSpeed) + extraSpeed;
        }

        void Rescale(float speed)
        {
            float current = (float)Math.Sqrt(VelX * VelX + VelZ * VelZ);
            if (current < 1e-4f) return;
            float k = speed / current;
            VelX *= k;
            VelZ *= k;
        }

        void Move(float dt)
        {
            BallX += VelX * dt;
            BallZ += VelZ * dt;
        }

        void Raise(PongEventKind kind, Side side)
        {
            var handler = Raised;
            if (handler != null) handler(new PongEvent(kind, side));
        }

        static float Clamp(float v, float lo, float hi)
        {
            return v < lo ? lo : (v > hi ? hi : v);
        }
    }
}
