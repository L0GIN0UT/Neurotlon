namespace Neurotlon.Games.Football
{
    // Механики футбола, которые игрок пробует по очереди в обучении: руление, обход конуса, удар, гол мимо манекена.
    public enum TutorialStep { Steer, Cone, Strike, Goal }

    // Условия «шаг обучения засчитан»: чистый класс без Unity. Игра подаёт положение мяча и события правил.
    // Одна механика на шаг; Begin начинает попытку шага с чистого листа. Все шаги волонтёр может пропустить (Enter).
    public sealed class FootballTutorial
    {
        public const float SteerGoal = 0.7f;            // насколько увести мяч от середины в каждую сторону

        bool wentLeft, wentRight;

        public TutorialStep Step { get; private set; }
        public bool Done { get; private set; }          // механика сработала (остаётся true до следующего Begin)
        public bool Retry { get; private set; }         // попытка провалена: песочницу надо завести заново

        public static TutorialStep[] Steps
        {
            get { return new[] { TutorialStep.Steer, TutorialStep.Cone, TutorialStep.Strike, TutorialStep.Goal }; }
        }

        // Настройки песочницы шага.
        public static FootballTuning Sandbox(FootballTuning tuning, TutorialStep step)
        {
            return tuning.CopyForTutorial(step == TutorialStep.Cone ? 1 : 0, 1, step == TutorialStep.Goal);
        }

        public static FootballElement ElementOf(TutorialStep step)
        {
            return step == TutorialStep.Steer || step == TutorialStep.Cone ? FootballElement.Snake : FootballElement.Gates;
        }

        // Подсказка шага: 1-2 коротких строки, только про эту механику.
        public static string TextFor(TutorialStep step, SensorMode mode)
        {
            switch (step)
            {
                case TutorialStep.Steer:
                    return mode == SensorMode.Two
                        ? NeurotlonTexts.Sensor1Left + ", " + NeurotlonTexts.Sensor2Right + ":\nуведите мяч влево и вправо"
                        : NeurotlonTexts.Tense + ": мяч идёт вправо, расслабьте: влево.\nУведите мяч в обе стороны";
                case TutorialStep.Cone: return "Обведите конус, не задев его";
                case TutorialStep.Strike: return NeurotlonTexts.TenseSharply + ": удар по воротам.\nЧем сильнее, тем быстрее мяч";
                default: return "Забейте гол мимо манекена:\nударьте, когда он уходит от середины";
            }
        }

        public void Begin(TutorialStep next)
        {
            Step = next;
            Done = false;
            Retry = false;
            wentLeft = wentRight = false;
        }

        // Попытка кончилась, а механика не сработала.
        public void MarkRetry()
        {
            if (!Done) Retry = true;
        }

        // Положение мяча поперёк полосы на шаге руления.
        public void ObserveBall(float x)
        {
            if (Done || Retry || Step != TutorialStep.Steer) return;
            if (x <= -SteerGoal) wentLeft = true;
            if (x >= SteerGoal) wentRight = true;
            if (wentLeft && wentRight) Done = true;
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
                default:
                    if (e.Kind == FootballEventKind.Goal) Done = true;
                    else if (e.Kind == FootballEventKind.Saved || e.Kind == FootballEventKind.Short
                        || e.Kind == FootballEventKind.ElementFinished) Retry = true;
                    break;
            }
        }
    }
}
