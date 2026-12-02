namespace Neurotlon
{
    // Общие формулировки для игрока: во всех играх и в лаунчере говорим одинаково. Датчик может стоять на любой мышце
    // (в футболе на ноге), поэтому не «рука» и не «кулак», а «мышца с датчиком». Названия сигналов (emg, eeg) не меняются.
    public static class NeurotlonTexts
    {
        public const string SensorMuscle = "мышца с датчиком";

        public const string Tense = "Напрягите мышцу с датчиком";
        public const string Relax = "Расслабьте мышцу с датчиком";
        public const string RelaxShort = "Расслабьте";
        public const string TenseThenRelax = "Напрягите мышцу с датчиком, затем расслабьте";
        public const string RelaxBeforeNext = "Расслабьте мышцу с датчиком, чтобы подготовить следующий раз";
        public const string Focus = "Сосредоточьтесь";
        public const string TenseSharply = "Резко напрягите мышцу с датчиком";      // бросок и удар по рывку

        // Два датчика (футбол): какой ведёт в какую сторону.
        public const string Sensor1Left = "Датчик 1 (влево)";
        public const string Sensor2Right = "Датчик 2 (вправо)";

        // Проба возможностей после обучения.
        public const string TrialTitle = "ПРОБА: очки не идут";
        public const string TrialEndHint = "Enter: закончить пробу";

        public const string TutorialDone = "Готово";
        public const string TestTitle = "ПРОВЕРКА";
        public const string TutorialRepeat = "Попробуйте ещё раз";
        public const string CallVolunteer = "Позовите волонтёра";

        public static string TrialTimeLeft(float seconds)
        {
            int whole = (int)System.Math.Ceiling(System.Math.Max(0f, seconds));
            return "Осталось " + (whole / 60) + ":" + (whole % 60).ToString("00");
        }

        public static string TutorialCounter(int step, int count)
        {
            return "Обучение: " + step + " из " + count;
        }
    }
}
