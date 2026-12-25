using System;

namespace Neurotlon.Games.Football
{
    // Футбол: змейка, потом ворота. Очки: балл за конус (S) и балл за гол (G); результат S + G, не больше MaxPoints.
    // Общий лимит duration_s считает игра (кит): элемент длится не дольше своего лимита и не дольше общего остатка.
    public sealed class FootballRules
    {
        readonly FootballTuning t;
        readonly ISteering steering;
        readonly FootballElement[] order;                // песочницам обучения нужен один элемент
        readonly IElement[] elements;
        int index;
        public event Action<FootballEvent> Raised;

        // Порядок элементов: змейка, потом ворота. element == "gates" (служебный параметр показа): сначала ворота.
        public static FootballElement[] Order(string element)
        {
            return element == "gates"
                ? new[] { FootballElement.Gates, FootballElement.Snake }
                : new[] { FootballElement.Snake, FootballElement.Gates };
        }

        public FootballRules(FootballTuning tuning, ISteering steering)
            : this(tuning, steering, Order(null))
        {
        }

        // keeper: ход манекена с рывками (зачёт); без него (обучение, проба) скорость постоянна.
        public FootballRules(FootballTuning tuning, ISteering steering, FootballElement[] order, KeeperMotion keeper = null)
        {
            t = tuning;
            Keeper = keeper ?? new KeeperMotion(tuning);
            this.steering = steering;
            this.order = order;
            elements = new IElement[order.Length];
            Begin(0);
        }

        public FootballTuning Tuning { get { return t; } }
        public KeeperMotion Keeper { get; private set; }
        public int CurrentIndex { get { return index; } }
        public bool Over { get; private set; }
        public IElement Current { get { return elements[index]; } }

        public int SnakePoints { get { return PointsOf(FootballElement.Snake); } }        // S
        public int GatePoints { get { return PointsOf(FootballElement.Gates); } }         // G

        public int MaxPoints { get; set; }                                                // 0: лимита нет

        public int Score
        {
            get
            {
                int sum = SnakePoints + GatePoints;
                return MaxPoints > 0 ? Math.Min(MaxPoints, sum) : sum;
            }
        }

        // Запись результата с баллами элементов. Сумма components всегда равна points: если Score срезан лимитом MaxPoints,
        // лишнее снимается сначала с ворот, потом со змейки.
        public ResultEntryData ResultFor(string participantCode)
        {
            var entry = NeurotlonResult.Completed(participantCode, Score);
            int snake = Math.Min(SnakePoints, entry.points);
            entry.components = new ResultComponents { snake = snake, goal = entry.points - snake };
            return entry;
        }

        // Сколько осталось элементу с учётом общего остатка времени игры.
        public float ElementTimeLeft(float totalLeft)
        {
            return Math.Max(0f, Math.Min(Current.TimeLeft, totalLeft));
        }

        public void Step(float dt, Muscles muscles, float? strike)
        {
            if (Over) return;
            var e = elements[index];
            e.Step(dt, muscles, strike);
            if (!e.Finished) return;
            if (index + 1 >= order.Length)
            {
                Over = true;
                Raise(new FootballEvent(FootballEventKind.GameOver, e.Kind, Score));
            }
            else Begin(index + 1);
        }

        int PointsOf(FootballElement kind)
        {
            int sum = 0;
            foreach (var e in elements) if (e != null && e.Kind == kind) sum += e.Points;
            return sum;
        }

        void Begin(int i)
        {
            index = i;
            IElement e;
            if (order[i] == FootballElement.Snake) e = new SnakeElement(t, steering);
            else e = new GatesElement(t, Keeper);
            e.Raised += Raise;
            elements[i] = e;
            Raise(new FootballEvent(FootballEventKind.ElementStarted, e.Kind, 0));
        }

        void Raise(FootballEvent e)
        {
            var handler = Raised;
            if (handler != null) handler(e);
        }
    }
}
