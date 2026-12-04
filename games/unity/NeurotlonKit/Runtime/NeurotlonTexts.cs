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
        // ЭЭГ: что делать игроку, зависит от задачи калибровки (hello.eeg_task); название полоски сигнала eeg.
        public const string EegHintAttention = "Внимательно следите глазами за точкой прицела: круг сужается";
        public const string EegHintCount = "Считайте в уме, как на калибровке: круг сужается";
        public const string AttentionBar = "ВНИМАНИЕ";
        public const string TenseSharply = "Резко напрягите мышцу с датчиком";      // бросок и удар по рывку

        // Два датчика (футбол): какой ведёт в какую сторону.
        public const string Sensor1Left = "Датчик 1 (влево)";
        public const string Sensor2Right = "Датчик 2 (вправо)";

        // Поток датчика мышцы плохой (sensor.quality) или мост не смог восстановить связь (sensor.gave_up).
        public const string MuscleSignalBad = "Плохой сигнал датчика мышцы: позовите волонтёра";
        public const string MuscleLinkGaveUp = "Связь с датчиком не восстановилась: позовите волонтёра";

        // Проба возможностей после обучения; на экране она называется тренировкой.
        public const string TrialTitle = "ТРЕНИРОВКА: очки не идут";
        public const string TrialNoScore = "Очки не идут";               // когда «Тренировка» уже стоит на плашке счёта
        public const string TrialEndHint = "Enter: начать игру";

        public const string TutorialStart = "Нажмите Enter, чтобы начать";   // под крупной карточкой нового шага
        public const string TutorialDone = "Готово";
        public const string TestTitle = "ПРОВЕРКА";
        public const string TutorialRepeat = "Попробуйте ещё раз";
        public const string CallVolunteer = "Позовите волонтёра";

        // eegTask: hello.eeg_task; нет поля (null): attention.
        public static string EegHint(string eegTask)
        {
            return eegTask == NeurotlonProtocol.EegTaskCount ? EegHintCount : EegHintAttention;
        }

        // Вместо TrialEndHint, пока волонтёру рано заканчивать (с ЭЭГ).
        public static string TrialEndWait(float seconds)
        {
            return "Закончить можно через " + (int)System.Math.Ceiling(System.Math.Max(0f, seconds)) + " с";
        }

        public static string TrialTimeLeft(float seconds)
        {
            int whole = (int)System.Math.Ceiling(System.Math.Max(0f, seconds));
            return "осталось " + whole + " с";
        }

        // Строка под заголовком плашки; labelled: «Тренировка» уже на плашке счёта, и плашка состоит из одной этой строки.
        public static string TrialLine(float seconds, bool labelled, float endWait = 0f)
        {
            string line = TrialTimeLeft(seconds) + " · " + (endWait > 0f ? TrialEndWait(endWait) : TrialEndHint);
            return labelled ? TrialNoScore + " · " + line : line;
        }

        public static string TutorialCounter(int step, int count)
        {
            return "Обучение: " + step + " из " + count;
        }
    }
}
