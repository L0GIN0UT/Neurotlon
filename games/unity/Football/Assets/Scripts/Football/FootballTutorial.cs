namespace Neurotlon.Games.Football
{
    // Механики футбола, которые игрок пробует по очереди в обучении: руление, обход конуса, удар, гол мимо манекена.
    public enum TutorialStep { Steer, Cone, Strike, Goal }

    // Условия «шаг обучения засчитан»: чистый класс без Unity. Игра подаёт положение мяча и события правил.
    // Одна механика на шаг. Begin начинает попытку; сделанная часть шага (сторона на рулении, отбитые мячи у ворот) при
    // повторе того же шага не пропадает. Все шаги волонтёр может пропустить (Enter).
    public sealed class FootballTutorial
    {
        public const float SteerGoal = 0.5f;            // насколько увести мяч в сторону от самого дальнего положения в другой
        public const int SavedBallsEnough = 3;          // столько долетевших и отбитых ударов засчитывают шаг «гол»: не везение
        public const int GoalStepBalls = 10;            // мячей в песочнице шага «гол»: манекен ходит без перескоков в середину

        float leftmost, rightmost;                      // крайние положения мяча в этой попытке (старт в середине)
        bool begun;

        public TutorialStep Step { get; private set; }
        public bool Done { get; private set; }          // механика сработала (остаётся true до следующего Begin)
        public bool Retry { get; private set; }         // попытка провалена: песочницу надо завести заново
        public bool WentLeft { get; private set; }
        public bool WentRight { get; private set; }
        public int SavedBalls { get; private set; }
        public int Progress { get { return (WentLeft ? 1 : 0) + (WentRight ? 1 : 0) + SavedBalls; } }

        public static TutorialStep[] Steps
        {
            get { return new[] { TutorialStep.Steer, TutorialStep.Cone, TutorialStep.Strike, TutorialStep.Goal }; }
        }

        // Настройки песочницы шага.
        public static FootballTuning Sandbox(FootballTuning tuning, TutorialStep step)
        {
            int balls = step == TutorialStep.Goal ? GoalStepBalls : 1;
            return tuning.CopyForTutorial(step == TutorialStep.Cone ? 1 : 0, balls, step == TutorialStep.Goal);
        }

        public static FootballElement ElementOf(TutorialStep step)
        {
            return step == TutorialStep.Steer || step == TutorialStep.Cone ? FootballElement.Snake : FootballElement.Gates;
        }

        // Подсказка шага: 2-3 коротких строки, только про эту механику.
        public static string TextFor(TutorialStep step, SensorMode mode)
        {
            switch (step)
            {
                case TutorialStep.Steer:
                    return mode == SensorMode.Two
                        ? NeurotlonTexts.SensorLeft + " — мяч влево\n" + NeurotlonTexts.SensorRight + " — мяч вправо\nУведите мяч в обе стороны"
                        : "Напрягите мышцу — мяч вправо\nРасслабьте — мяч влево\nУведите мяч в обе стороны";
                case TutorialStep.Cone: return "Обойдите конус мячом\nНе заденьте его\nСледующий — с другой стороны";
                case TutorialStep.Strike: return NeurotlonTexts.TenseSharply + ": удар\nСлабый мяч не докатится";
                default: return "Подождите, пока манекен уйдёт в сторону\n" + NeurotlonTexts.TenseSharply;
            }
        }

        public void Begin(TutorialStep next)
        {
            if (!begun || next != Step || Done)
            {
                WentLeft = WentRight = false;
                SavedBalls = 0;
            }
            begun = true;
            Step = next;
            Done = false;
            Retry = false;
            leftmost = rightmost = 0f;
        }

        // Попытка кончилась, а механика не сработала.
        public void MarkRetry()
        {
            if (!Done) Retry = true;
        }

        // Положение мяча поперёк полосы на шаге руления. Считается само движение: на двух датчиках, уведя мяч влево,
        // игрок ведёт его вправо и не обязан уйти так же далеко за середину.
        public void ObserveBall(float x)
        {
            if (Done || Retry || Step != TutorialStep.Steer) return;
            leftmost = System.Math.Min(leftmost, x);
            rightmost = System.Math.Max(rightmost, x);
            if (rightmost - x >= SteerGoal) WentLeft = true;
            if (x - leftmost >= SteerGoal) WentRight = true;
            if (WentLeft && WentRight) Done = true;
        }

        public void ObserveEvent(FootballEvent e)
        {
            if (Done || Retry) return;
            switch (Step)
            {
                case TutorialStep.Steer:
                    if (e.Kind == FootballEventKind.ElementFinished) Retry = true;
                    break;
                case TutorialStep.Cone:
                    if (e.Kind == FootballEventKind.Touch) Retry = true;
                    else if (e.Kind == FootballEventKind.ElementFinished)
                    {
                        if (e.Points > 0) Done = true;
                        else Retry = true;
                    }
                    break;
                case TutorialStep.Strike:
                    if (e.Kind == FootballEventKind.Goal) Done = true;
                    else if (e.Kind == FootballEventKind.Short || e.Kind == FootballEventKind.ElementFinished) Retry = true;
                    break;
                default:
                    // слабый удар не засчитывается, но песочница не заводится заново: следующий мяч, манекен ходит дальше
                    if (e.Kind == FootballEventKind.Goal) Done = true;
                    else if (e.Kind == FootballEventKind.Saved) Done = ++SavedBalls >= SavedBallsEnough;
                    else if (e.Kind == FootballEventKind.ElementFinished) Retry = true;
                    break;
            }
        }
    }
}
