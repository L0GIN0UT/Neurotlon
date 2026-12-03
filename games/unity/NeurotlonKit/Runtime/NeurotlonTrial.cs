using System;
using System.Globalization;

namespace Neurotlon
{
    // Ход пробы возможностей без Unity: тестируется отдельно. Игрок свободно пробует игру, очки не идут. Проба кончается
    // по времени или раньше, когда волонтёр нажал Enter (End). Пока игра на паузе, Update не зовут: время не идёт.
    // С ЭЭГ по пробе мост уточняет шкалу: раньше EegMinSeconds (или всей пробы, если она короче) её не закончить, а о
    // начале и настоящем конце сообщает report. Прерванная проба (Esc, aborted) конца не сообщает, проба нулевой
    // длительности не сообщает ничего.
    public sealed class NeurotlonTrial
    {
        public const float DefaultSeconds = 60f;
        public const float EegMinSeconds = 30f;          // TRIAL_MIN_S из neurotlon_contracts.eeg_blocks
        public const string SecondsArg = "--trial-seconds";

        readonly float minSeconds;
        readonly Action<string> report;
        float elapsed;
        bool reportedEnd;

        public float TimeLeft { get; private set; }
        public bool Finished { get { return TimeLeft <= 0f; } }

        // Сколько секунд ещё нельзя закончить досрочно; 0: можно.
        public float EndWaitLeft { get { return Finished ? 0f : Math.Max(0f, minSeconds - elapsed); } }

        // usesEeg: eeg есть в launch.signals. report получает TrialEventStart и TrialEventEnd; без ЭЭГ не зовётся.
        public NeurotlonTrial(float seconds, bool usesEeg = false, Action<string> report = null)
        {
            TimeLeft = Math.Max(0f, seconds);
            minSeconds = usesEeg ? Math.Min(EegMinSeconds, TimeLeft) : 0f;
            if (!usesEeg || Finished) return;
            this.report = report;
            if (report != null) report(NeurotlonProtocol.TrialEventStart);
        }

        public void Update(float dt)
        {
            float step = Math.Min(TimeLeft, Math.Max(0f, dt));
            elapsed += step;
            TimeLeft -= step;
            ReportEnd();
        }

        // Закончить досрочно. false: ещё рано (EndWaitLeft).
        public bool End()
        {
            if (EndWaitLeft > 0f) return false;
            TimeLeft = 0f;
            ReportEnd();
            return true;
        }

        void ReportEnd()
        {
            if (!Finished || reportedEnd || report == null) return;
            reportedEnd = true;
            report(NeurotlonProtocol.TrialEventEnd);
        }

        // «--trial-seconds N» из аргументов запуска; нет параметра или мусор: fallback. 0 и меньше: пробы нет.
        public static float SecondsFromArgs(string[] args, float fallback)
        {
            for (int i = 0; i < args.Length - 1; i++)
            {
                float value;
                if (args[i] == SecondsArg && float.TryParse(args[i + 1], NumberStyles.Float, CultureInfo.InvariantCulture, out value)
                    && !float.IsNaN(value))
                {
                    return Math.Max(0f, value);
                }
            }
            return fallback;
        }
    }
}
