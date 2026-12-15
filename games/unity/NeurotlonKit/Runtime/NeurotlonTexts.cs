namespace Neurotlon
{
    // Общие формулировки для игрока: во всех играх и в лаунчере говорим одинаково. Датчик может стоять на любой мышце
    // (в футболе на ноге), поэтому не «рука» и не «кулак», а «мышца с датчиком». Названия сигналов (emg, eeg) не меняются.
    public static class NeurotlonTexts
    {
        public const string Tense = "Напрягите мышцу с датчиком";
        public const string Relax = "Расслабьте мышцу с датчиком";
        public const string RelaxShort = "Расслабьте";
        public const string TenseThenRelax = "Напрягите мышцу с датчиком, затем расслабьте";
        public const string RelaxBeforeNext = "Расслабьте мышцу с датчиком, чтобы подготовить следующий раз";
        public const string TenseSharply = "Резко напрягите мышцу";                  // бросок и удар по рывку

        // Два датчика (футбол): какой ведёт в какую сторону.
        public const string SensorLeft = "Левый датчик";
        public const string SensorRight = "Правый датчик";

        // Чей датчик потерян (экран паузы). Два датчика мышц нумеруются, как при назначении.
        public const string Sensor1 = "Датчик 1";
        public const string Sensor2 = "Датчик 2";
        public const string SensorMuscle = "Датчик на мышце";
        public const string SensorHead = "Датчик на голове";

        public const string CallVolunteer = "Позовите волонтёра";

        // Служебные экраны кита. Перенос строки — часть текста.
        public const string Connecting = "Подключаем датчики…\nПодождите";
        public const string CountdownTitle = "Очки считаются";
        public const string SensorLostTitle = "Пауза: нет сигнала";
        public const string ConfirmAbortTitle = "Прервать игру?";
        public const string ConfirmAbortKeys = "Enter — играть дальше\nEsc — прервать";
        public const string GameOver = "Игра окончена";
        public const string GameAborted = "Игра прервана";
        public const string LaunchFailed = "Игра не запустилась";          // подробность только в журнале

        // Поток датчика мышцы плохой (sensor.quality) или мост не смог восстановить связь (sensor.gave_up).
        public const string MuscleSignalBad = "Плохой сигнал датчика\n" + CallVolunteer;
        public const string MuscleLinkGaveUp = "Датчик не отвечает\n" + CallVolunteer;

        // Проба возможностей после обучения; на экране она называется тренировкой. Practice и Learning стоят
        // вместо счёта, пока очки не идут.
        public const string Practice = "Тренировка";
        public const string Learning = "Обучение";

        public const string TutorialStart = "Волонтёр: нажмите Enter";   // под крупной карточкой нового шага
        public const string TutorialDone = "Готово";
        public const string TestTitle = "ПРОВЕРКА";
        public const string TutorialRepeat = "Попробуйте ещё раз";

        // Сколько секунд осталось до отмены игры без датчика.
        public static string SensorLostCountdown(float seconds)
        {
            return "До отмены игры: " + WholeSeconds(seconds) + " с";
        }

        // Плашка пробы. endWait > 0: волонтёру ещё рано заканчивать (с ЭЭГ).
        public static string TrialText(float seconds, float endWait = 0f)
        {
            if (endWait > 0f) return "Очки не считаются\nВолонтёр: Enter через " + WholeSeconds(endWait) + " с";
            return "Это тренировка\nЕщё " + WholeSeconds(seconds) + " с\nВолонтёр: Enter — играть на очки";
        }

        static int WholeSeconds(float seconds)
        {
            return (int)System.Math.Ceiling(System.Math.Max(0f, seconds));
        }

        public static string TutorialCounter(int step, int count)
        {
            return Learning + ": " + step + " из " + count;
        }
    }
}
