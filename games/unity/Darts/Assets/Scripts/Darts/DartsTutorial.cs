namespace Neurotlon.Games.Darts
{
    // Условия шагов обучения дартса без Unity: тестируются отдельно. По шагу на механику, каждый волонтёр может пропустить.
    // Шаг 0 «Сосредоточение»: сосредоточение держится не ниже FocusLevel непрерывно FocusHoldSeconds.
    // Шаг 1 «Бросок»: засчитан по событию DartsEventKind.Throw (дротик вылетел).
    // Шаг 2 «Сильный бросок»: дротик долетел до мишени (слабый не долетает).
    public sealed class DartsTutorial
    {
        public const int FocusStep = 0;
        public const int ThrowStep = 1;
        public const int StrongStep = 2;
        public const int StepCount = 3;

        public const float FocusLevel = 0.6f;
        public const float FocusHoldSeconds = 0.5f;

        float focusHeld;
        bool threw;
        bool reached;
        bool done;

        // Сколько секунд подряд сосредоточение не ниже порога.
        public float FocusHeld { get { return focusHeld; } }

        // Шаг уже засчитан (остаётся true, пока показано «Готово»).
        public bool Done { get { return done; } }

        // Новая попытка шага: накопленное сбрасывается.
        public void Reset()
        {
            focusHeld = 0f;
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
        public bool Update(int step, float dt, float concentration)
        {
            if (done) return true;
            if (step == FocusStep)
            {
                if (concentration >= FocusLevel) focusHeld += dt;
                else focusHeld = 0f;
                done = focusHeld >= FocusHoldSeconds;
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
