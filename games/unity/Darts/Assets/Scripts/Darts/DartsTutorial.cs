namespace Neurotlon.Games.Darts
{
    // Условия шагов обучения дартса без Unity: тестируются отдельно. По шагу на механику, каждый волонтёр может пропустить.
    // Шаг 0 «Глаза»: круг стал узким (DartsEyesCircle.IsNarrow).
    // Шаг 1 «Бросок»: засчитан по событию DartsEventKind.Throw (дротик вылетел).
    // Шаг 2 «Сильный бросок»: дротик долетел до мишени (слабый не долетает).
    public sealed class DartsTutorial
    {
        public const int EyesStep = 0;
        public const int ThrowStep = 1;
        public const int StrongStep = 2;
        public const int StepCount = 3;

        bool threw;
        bool reached;
        bool done;

        // Шаг уже засчитан (остаётся true, пока показано «Готово»).
        public bool Done { get { return done; } }

        // Новая попытка шага: накопленное сбрасывается.
        public void Reset()
        {
            threw = false;
            reached = false;
            done = false;
        }

        // Событие правил: запоминаем вылет дротика и долетел ли он.
        public void NoteEvent(DartsEvent e)
        {
            if (e.Kind == DartsEventKind.Throw) threw = true;
            else if (e.Kind == DartsEventKind.Hit && !e.Short) reached = true;
        }

        // Каждый кадр шага. Возвращает true, когда механика шага сработала (и дальше остаётся true).
        public bool Update(int step, bool circleNarrow)
        {
            if (done) return true;
            if (step == EyesStep)
            {
                done = circleNarrow;
            }
            else if (step == ThrowStep)
            {
                done = threw;
            }
            else if (step == StrongStep)
            {
                done = reached;
            }
            return done;
        }
    }
}
