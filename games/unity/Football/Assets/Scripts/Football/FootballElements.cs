using System;

namespace Neurotlon.Games.Football
{
    public enum FootballEventKind { ElementStarted, Touch, Kick, Goal, Saved, Short, ElementFinished, GameOver }

    public struct FootballEvent
    {
        public readonly FootballEventKind Kind;
        public readonly FootballElement Element;
        public readonly int Points;                 // у Touch это номер конуса

        public FootballEvent(FootballEventKind kind, FootballElement element, int points)
        {
            Kind = kind;
            Element = element;
            Points = points;
        }
    }

    // Один элемент футбола. Правила чистые: без сцены.
    public interface IElement
    {
        FootballElement Kind { get; }
        bool Finished { get; }
        int Points { get; }                 // набрано сейчас
        int MaxPoints { get; }
        float TimeLeft { get; }
        bool ReadyForStrike { get; }        // элемент ждёт удара
        void Step(float dt, Muscles muscles, float? strike);
        event Action<FootballEvent> Raised;
    }

    public abstract class ElementBase : IElement
    {
        protected readonly FootballTuning T;

        public abstract FootballElement Kind { get; }
        public abstract int Points { get; }
        public abstract int MaxPoints { get; }
        public virtual bool ReadyForStrike { get { return false; } }
        public bool Finished { get; private set; }
        public float TimeLeft { get; private set; }
        public event Action<FootballEvent> Raised;

        protected ElementBase(FootballTuning t, float seconds)
        {
            T = t;
            TimeLeft = seconds;
        }

        public void Step(float dt, Muscles muscles, float? strike)
        {
            if (Finished) return;
            TimeLeft = Math.Max(0f, TimeLeft - dt);
            Update(dt, muscles, strike);
            if (!Finished && TimeLeft <= 0f) Finish();                 // несделанное даёт 0
        }

        protected abstract void Update(float dt, Muscles muscles, float? strike);

        protected void Finish()
        {
            Finished = true;
            Raise(FootballEventKind.ElementFinished, Points);
        }

        protected void Raise(FootballEventKind kind, int points)
        {
            var handler = Raised;
            if (handler != null) handler(new FootballEvent(kind, Kind, points));
        }
    }

    public enum ConeMark { Pending, Scored, Lost }

    // Змейка: мяч катится вперёд, мышцы рулят. Балл за конус, который не сбит и обойдён с нужной стороны: первый с любой,
    // каждый следующий со стороны, противоположной фактической стороне предыдущего.
    public sealed class SnakeElement : ElementBase
    {
        struct Cone
        {
            public bool knocked, passed, rightSide;
            public int side;                // −1 слева, +1 справа, 0 не определена
        }

        readonly ISteering steering;
        readonly Cone[] cones;

        public override FootballElement Kind { get { return FootballElement.Snake; } }
        public float X { get; private set; }
        public float Y { get; private set; }
        public override int MaxPoints { get { return cones.Length; } }

        public float FinishY
        {
            get { return cones.Length > 0 ? T.ConeY[cones.Length - 1] + T.FinishPastLastCone : T.StartY + T.FreeTrackLength; }
        }

        public SnakeElement(FootballTuning t, ISteering steering) : base(t, t.SnakeSeconds)
        {
            this.steering = steering;
            cones = new Cone[t.ConeY.Length];
            Y = t.StartY;
        }

        public ConeMark MarkOf(int i)
        {
            if (cones[i].knocked) return ConeMark.Lost;
            if (!cones[i].passed) return ConeMark.Pending;
            return cones[i].rightSide ? ConeMark.Scored : ConeMark.Lost;
        }

        public override int Points
        {
            get
            {
                int sum = 0;
                for (int i = 0; i < cones.Length; i++) if (MarkOf(i) == ConeMark.Scored) sum++;
                return sum;
            }
        }

        protected override void Update(float dt, Muscles muscles, float? strike)
        {
            float fromX = X, fromY = Y;
            X = Math.Max(-T.LateralMax, Math.Min(T.LateralMax, steering.Step(X, dt, muscles)));
            Y += T.ForwardSpeed * dt;
            for (int i = 0; i < cones.Length; i++)
            {
                float coneY = T.ConeY[i];
                if (!cones[i].passed && fromY < coneY && Y >= coneY) Pass(i, fromX + (X - fromX) * (coneY - fromY) / (Y - fromY));
                if (!cones[i].knocked && SegmentDistance(fromX, fromY, X, Y, 0f, coneY) < T.TouchRadius)
                {
                    cones[i].knocked = true;
                    Raise(FootballEventKind.Touch, i);
                }
            }
            if (Y >= FinishY) Finish();
        }

        // Мяч поравнялся с конусом в точке x. Сторона сбитого конуса тоже считается стороной обхода.
        void Pass(int i, float x)
        {
            int required = i > 0 ? -cones[i - 1].side : 0;
            int side = Math.Sign(x);
            cones[i].passed = true;
            cones[i].rightSide = required == 0 || side == required;
            cones[i].side = side != 0 ? side : required;
        }

        static float SegmentDistance(float ax, float ay, float bx, float by, float px, float py)
        {
            float dx = bx - ax, dy = by - ay;
            float length = dx * dx + dy * dy;
            float k = length > 0f ? Math.Max(0f, Math.Min(1f, ((px - ax) * dx + (py - ay) * dy) / length)) : 0f;
            float x = ax + dx * k - px, y = ay + dy * k - py;
            return (float)Math.Sqrt(x * x + y * y);
        }
    }

    // Манекен ходит по штанге равномерно: из середины вправо, до края, обратно до другого края и так далее.
    public static class KeeperPath
    {
        // Отклонение от середины ворот (вправо с места игрока) через seconds после начала.
        public static float OffsetAt(float seconds, float amplitude, float speed)
        {
            if (amplitude <= 0f) return 0f;
            float s = (speed * seconds + amplitude) % (4f * amplitude);
            return s < 2f * amplitude ? s - amplitude : 3f * amplitude - s;
        }
    }

    public enum ShotOutcome { Goal, Saved, Short }

    // Что будет с ударом: известно сразу, потому что манекен ходит равномерно.
    public struct Shot
    {
        public float Force;
        public float Power;             // сила сверх порога, 0…1
        public float Speed;             // м/с
        public float Distance;          // докуда долетит мяч от отметки, м
        public float Duration;          // с
        public ShotOutcome Outcome;

        // clock: секунды хода манекена в момент удара.
        public static Shot Plan(FootballTuning t, float force, float clock)
        {
            var shot = new Shot { Force = force };
            if (!NeurotlonStrike.Reaches(force, t.MinForce))
            {
                float share = t.MinForce > 0f ? Math.Max(0f, force) / t.MinForce : 0f;
                shot.Distance = Math.Max(0.2f, share * (t.KeeperDistance - t.WeakStopGap));
                shot.Duration = t.WeakRollSeconds;
                shot.Speed = 2f * shot.Distance / shot.Duration;
                shot.Outcome = ShotOutcome.Short;
                return shot;
            }
            shot.Power = NeurotlonStrike.Power01(force, t.MinForce);
            shot.Speed = t.MinShotSpeed + (t.MaxShotSpeed - t.MinShotSpeed) * shot.Power;
            bool saved = false;
            if (t.KeeperEnabled)
            {
                float offset = KeeperPath.OffsetAt(clock + t.KeeperDistance / shot.Speed, t.EffectiveKeeperAmplitude, t.KeeperSpeed);
                saved = Math.Abs(offset) <= t.EffectiveKeeperWidth * 0.5f + t.BallRadius;      // мяч летит в середину ворот
            }
            shot.Outcome = saved ? ShotOutcome.Saved : ShotOutcome.Goal;
            shot.Distance = saved ? t.KeeperDistance : t.ShotDistance;
            shot.Duration = shot.Distance / shot.Speed;
            return shot;
        }
    }

    // Ворота: несколько мячей по очереди, удар всегда прямо в середину ворот, перед ними ходит манекен. Гол даёт 1 балл.
    public sealed class GatesElement : ElementBase
    {
        public enum PhaseKind { Aiming, Flying, Settling }

        readonly ShotOutcome[] outcomes;
        float clock;                    // ход манекена
        float phaseTime;

        public override FootballElement Kind { get { return FootballElement.Gates; } }
        public PhaseKind Phase { get; private set; }
        public int BallsTaken { get; private set; }
        public Shot LastShot { get; private set; }
        public override int MaxPoints { get { return outcomes.Length; } }
        public override bool ReadyForStrike { get { return !Finished && Phase == PhaseKind.Aiming; } }
        public float KeeperOffset { get { return KeeperPath.OffsetAt(clock, T.EffectiveKeeperAmplitude, T.KeeperSpeed); } }
        public float FlightProgress { get { return Phase == PhaseKind.Flying ? Math.Min(1f, phaseTime / LastShot.Duration) : 0f; } }
        public float SettleProgress { get { return Phase == PhaseKind.Settling ? Math.Min(1f, phaseTime / T.AttemptPauseSeconds) : 0f; } }

        public GatesElement(FootballTuning t) : base(t, t.GateSeconds)
        {
            outcomes = new ShotOutcome[t.Balls];
        }

        // Исход удара i или null, если он ещё не сделан.
        public ShotOutcome? OutcomeOf(int i)
        {
            return i < BallsTaken ? outcomes[i] : (ShotOutcome?)null;
        }

        public override int Points
        {
            get
            {
                int sum = 0;
                for (int i = 0; i < BallsTaken; i++) if (outcomes[i] == ShotOutcome.Goal) sum++;
                return sum;
            }
        }

        protected override void Update(float dt, Muscles muscles, float? strike)
        {
            clock += dt;
            phaseTime += dt;
            switch (Phase)
            {
                case PhaseKind.Aiming:
                    if (!strike.HasValue) return;
                    LastShot = Shot.Plan(T, strike.Value, clock);
                    Enter(PhaseKind.Flying);
                    Raise(FootballEventKind.Kick, 0);
                    break;
                case PhaseKind.Flying:
                    if (phaseTime >= LastShot.Duration) Land();
                    break;
                default:
                    if (phaseTime >= T.AttemptPauseSeconds) Enter(PhaseKind.Aiming);
                    break;
            }
        }

        void Enter(PhaseKind next)
        {
            Phase = next;
            phaseTime = 0f;
        }

        void Land()
        {
            var outcome = LastShot.Outcome;
            outcomes[BallsTaken] = outcome;
            BallsTaken++;
            Enter(PhaseKind.Settling);
            var kind = outcome == ShotOutcome.Goal ? FootballEventKind.Goal
                : (outcome == ShotOutcome.Saved ? FootballEventKind.Saved : FootballEventKind.Short);
            Raise(kind, outcome == ShotOutcome.Goal ? 1 : 0);
            if (BallsTaken >= outcomes.Length) Finish();
        }
    }
}
