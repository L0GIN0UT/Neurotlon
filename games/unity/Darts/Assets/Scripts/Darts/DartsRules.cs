using System;
using Neurotlon;

namespace Neurotlon.Games.Darts
{
    public enum DartsPhase { Aiming, Flying, Showing, Over }

    public enum DartsEventKind { Throw, Hit, GameOver }

    public struct DartsEvent
    {
        public readonly DartsEventKind Kind;
        public readonly int Points;
        public readonly bool Short;                 // слабый бросок: дротик не долетел до мишени

        public DartsEvent(DartsEventKind kind, int points, bool isShort = false)
        {
            Kind = kind;
            Points = points;
            Short = isShort;
        }
    }

    // Настройки дартса в одном месте. Единицы: метры на плоскости мишени (мишень увеличена в 1,6 раза,
    // см. ArtSource/Darts; те же радиусы в make_face.py), секунды, сила и уровни сигналов 0..1.
    public sealed class DartsTuning
    {
        public int Throws = NeurotlonProtocol.DartsThrowsDefault;     // launch.rules.throws
        public float TwoPointRadius = 0.080f;       // зелёный центр: граница 2 очков
        public float OnePointRadius = 0.1712f;      // оранжевое кольцо: граница 1 очка
        public float BoardRadius = 0.3608f;         // вся мишень

        public float CircleMaxFactor = 1.10f;       // самая большая окружность прицела: во столько раз больше мишени
        // самая маленькая: край зелёной зоны, при ней любой долетевший бросок даёт 2 очка
        public float CircleMinRadius { get { return TwoPointRadius; } }
        public float EegAverageSeconds = 1f;        // цель сужения: среднее eeg за это время с закрытыми глазами
        public float CircleTailSeconds = 1f;        // на столько запаздывает расширение: value падает раньше eyes_closed
        public float CircleHoldSeconds = NeurotlonProtocol.CircleHoldDefault;       // launch.rules.circle_hold_s
        public float CircleExpandSeconds = NeurotlonProtocol.CircleExpandDefault;   // launch.rules.circle_expand_s
        public float NarrowFrom = 0.6f;             // круг «узкий»: сузился не меньше чем на эту долю диапазона
        public float AimSegmentSeconds = 0.7f;      // как часто точка прицела получает новое направление
        public float AimControlInner = 0.6f;        // 0..1: чем больше, тем дальше от центра окружности гуляет точка
        public float EegSmoothSeconds = 0.6f;       // с этой постоянной круг идёт к цели при закрытых глазах

        public float MinForce = NeurotlonProtocol.ReachForceDefault;   // launch.rules.reach_force: слабее дротик не долетает
        public float StrikeOnLevel = NeurotlonStrike.DefaultOnLevel;    // мост без burst: рывок это подъём уровня мышцы до этого
        public float StrikeOffLevel = NeurotlonStrike.DefaultOffLevel;  // после опускания до этого
        public float StrikeTimeoutSeconds = NeurotlonBridgeStrikeSource.DefaultStrikeTimeoutSeconds;   // сколько ждать strike
        public float AimLagSeconds = NeurotlonBridgeStrikeSource.EstimateWindowSeconds;   // обычная задержка силы после рывка

        public float FlightSecondsWeak = 0.65f;     // полёт при силе на пороге
        public float FlightSecondsStrong = 0.30f;   // и при максимальной
        public float DropSeconds = 0.75f;           // падение недолетевшего дротика
        public float ShortReachMin = 0.35f;         // доля пути до мишени у самого слабого броска
        public float ShortReachMax = 0.80f;         // и у почти достаточного
        public float OutroSeconds = 2.5f;           // после последнего броска: дротик в мишени и очки, потом итог
        public float ShowSeconds = 1.1f;            // сколько показывается результат броска

        public float CircleMaxRadius { get { return BoardRadius * CircleMaxFactor; } }
    }

    // Правила дартса без Unity: тестируются отдельно. Точка прицела гуляет внутри окружности (DartsAimCircle).
    // Бросок по рывку мышцы с силой: слабее MinForce дротик не долетает и попытка потрачена, иначе летит в точку
    // прицела на момент рывка, чем сильнее, тем быстрее. Очки по кольцам: 2 / 1 / 0.
    // Тренировочные правила (practice, для обучения и пробы): бросков сколько угодно, очки не копятся.
    public sealed class DartsRules
    {
        readonly DartsTuning t;
        readonly DartsAimCircle aim;
        readonly int[] results;
        float phaseTimer;

        public event Action<DartsEvent> Raised;

        public bool Practice { get; private set; }
        public DartsPhase Phase { get; private set; }
        public int ThrowsMade { get; private set; }
        public int Score { get; private set; }
        public int LastPoints { get; private set; }
        public float HitX { get; private set; }             // куда направлен последний бросок
        public float HitZ { get; private set; }
        public bool ShortThrow { get; private set; }        // последний бросок не долетает
        public float Reach { get; private set; }            // доля пути до мишени: 1, если долетает
        public float FlightSeconds { get; private set; }    // длительность последнего полёта
        public float AimX { get { return aim.X; } }
        public float AimZ { get { return aim.Z; } }
        public float Radius { get { return aim.Radius; } }
        public DartsEyesCircle Circle { get { return aim.Eyes; } }
        public float Progress { get; private set; }         // ход полёта 0..1
        public DartsTuning Tuning { get { return t; } }

        // Игра готова принять бросок: прицел активен.
        public bool ReadyToThrow { get { return Phase == DartsPhase.Aiming; } }

        public DartsRules(DartsTuning tuning, Func<float> random01, bool practice = false)
        {
            t = tuning;
            Practice = practice;
            aim = new DartsAimCircle(tuning, random01);
            results = new int[tuning.Throws];
            for (int i = 0; i < results.Length; i++) results[i] = -1;
            Reach = 1f;
            Phase = DartsPhase.Aiming;
        }

        // Результат i-го зачётного броска: 0, 1, 2 или -1, пока не брошен (в тренировке всегда -1).
        public int ResultOf(int index)
        {
            return results[index];
        }

        // Очки в результат секции с учётом лимита из launch (0: лимита нет). Тренировка в результат не идёт.
        public int ResultPoints(int maxPoints)
        {
            if (Practice) return 0;
            return maxPoints > 0 ? Math.Min(Score, maxPoints) : Score;
        }

        // eeg: текущее значение 0..1 или null, если сигнала сейчас нет (артефакт, нет контакта). eyesClosed: из того же отсчёта.
        public void Step(float dt, float? eeg, bool eyesClosed = false)
        {
            if (Phase == DartsPhase.Over) return;
            aim.Step(dt, eeg, eyesClosed);
            if (Phase == DartsPhase.Flying)
            {
                phaseTimer -= dt;
                Progress = Math.Min(1f, 1f - phaseTimer / FlightSeconds);
                if (phaseTimer <= 0f) Land();
            }
            else if (Phase == DartsPhase.Showing)
            {
                phaseTimer -= dt;
                if (phaseTimer <= 0f) NextThrow();
            }
        }

        // Кадр без управления: брошенный дротик долетает и показывается, а прицел и круг стоят, глаза их не меняют.
        public void StepIdle(float dt)
        {
            if (Phase == DartsPhase.Flying || Phase == DartsPhase.Showing) Step(dt, null);
        }

        // Очки за попадание в точку (x, z) на плоскости мишени относительно центра.
        public static int PointsFor(DartsTuning t, float x, float z)
        {
            float r = (float)Math.Sqrt(x * x + z * z);
            if (r <= t.TwoPointRadius) return 2;
            if (r <= t.OnePointRadius) return 1;
            return 0;
        }

        // Рывок силой force 0..1. true, если бросок сделан; вне готовности (полёт, показ, конец) игнорируется.
        // lagSeconds: сколько назад был рывок (IStrikeSource.LagSeconds); без него обычная задержка из настроек.
        public bool Throw(float force, float? lagSeconds = null)
        {
            if (!ReadyToThrow) return false;
            float x, z;
            aim.PointAgo(lagSeconds ?? t.AimLagSeconds, out x, out z);
            HitX = x;
            HitZ = z;
            ShortThrow = !NeurotlonStrike.Reaches(force, t.MinForce);
            if (ShortThrow)
            {
                float share = t.MinForce > 0f ? Math.Max(0f, Math.Min(1f, force / t.MinForce)) : 0f;
                Reach = t.ShortReachMin + (t.ShortReachMax - t.ShortReachMin) * share;
                FlightSeconds = t.DropSeconds;
                LastPoints = 0;
            }
            else
            {
                float power = NeurotlonStrike.Power01(force, t.MinForce);
                Reach = 1f;
                FlightSeconds = t.FlightSecondsWeak + (t.FlightSecondsStrong - t.FlightSecondsWeak) * power;
                LastPoints = PointsFor(t, x, z);
            }
            Phase = DartsPhase.Flying;
            phaseTimer = FlightSeconds;
            Progress = 0f;
            Raise(DartsEventKind.Throw, 0);
            return true;
        }

        void Land()
        {
            if (!Practice)
            {
                results[ThrowsMade] = LastPoints;
                Score += LastPoints;
            }
            ThrowsMade++;
            Phase = DartsPhase.Showing;
            phaseTimer = t.ShowSeconds;
            Progress = 1f;
            Raise(DartsEventKind.Hit, LastPoints);
        }

        void NextThrow()
        {
            if (!Practice && ThrowsMade >= t.Throws)
            {
                Phase = DartsPhase.Over;
                Raise(DartsEventKind.GameOver, Score);
                return;
            }
            Phase = DartsPhase.Aiming;
        }

        void Raise(DartsEventKind kind, int points)
        {
            var handler = Raised;
            if (handler != null) handler(new DartsEvent(kind, points, ShortThrow));
        }
    }
}
