using System;

namespace Neurotlon
{
    // Ход обучения без Unity: тестируется отдельно. Игрок пробует механики по одной. Сначала подсказка показана крупной
    // карточкой и ждёт Enter, чтобы её успели прочитать (механика в это время не считается), потом идёт попытка. Шаг засчитан, когда механика
    // сработала (игра сообщает об этом в Update); не сработала за StepSeconds, шаг начинается заново (песочница
    // сбрасывается); после HelpAfterTimeouts неудач просят волонтёра. Волонтёр может пропустить шаг (Skip, клавиша Enter).
    // Последний шаг заканчивает обучение (State == Finished).
    public sealed class NeurotlonTutorial
    {
        public const float StepSeconds = 20f;           // на одну попытку шага
        public const float EnterGuardSeconds = 0.5f;    // столько Enter не действует после появления карточки и начала попытки
        public const string ReadSecondsArg = "--tutorial-read-seconds";     // показ и проверка без человека: карточка закрывается сама
        public const float DoneShowSeconds = 1.5f;      // сколько показывается «Готово»
        public const int HelpAfterTimeouts = 2;         // после стольких неудач на шаге: «Позовите волонтёра»

        public enum Phase { Reading, Trying, Done, Finished }

        readonly int count;
        readonly Func<int, bool> skippable;              // можно ли пропустить шаг клавишей Enter (шаги-проверки нельзя)
        readonly Func<int, float> timeout;               // сколько секунд на одну попытку шага
        float doneLeft;
        float tried;                                    // сколько секунд идёт текущая попытка шага
        float shown;                                    // сколько секунд назад появилась карточка или началась попытка

        // Больше нуля: карточка сама закрывается через столько секунд (параметр ReadSecondsArg). Иначе ждёт Enter.
        public float AutoReadSeconds { get; set; }

        // Не засчитывать шаг раньше стольких секунд после начала попытки (для показа: успеть прочитать подсказку). По умолчанию 0.
        public float MinTrySeconds { get; set; }

        public int Count { get { return count; } }
        public bool CanSkipNow { get { return State != Phase.Finished && skippable(Index); } }
        public int Index { get; private set; }                  // текущий шаг, с нуля
        public Phase State { get; private set; }
        public float TimeLeft { get; private set; }             // до конца попытки
        public int Timeouts { get; private set; }               // неудачи на текущем шаге
        public bool NeedsHelp { get { return State == Phase.Trying && Timeouts >= HelpAfterTimeouts; } }
        public bool InPlay { get { return State == Phase.Trying || State == Phase.Done; } }          // песочница живёт: чтение уже закончилось

        // Шаг начался (первый раз или заново после неудачи): игра готовит песочницу под него.
        public event Action<int> StepStarted;

        // Началась попытка (чтение закончилось или это повтор): игра сбрасывает счётчики условия шага.
        public event Action<int> TryStarted;

        public NeurotlonTutorial(int stepCount) : this(stepCount, null, null)
        {
        }

        // skippable(i): можно ли пропустить шаг i (по умолчанию все); timeout(i): секунд на попытку шага i (по умолчанию StepSeconds).
        public NeurotlonTutorial(int stepCount, Func<int, bool> skippable, Func<int, float> timeout)
        {
            count = stepCount;
            this.skippable = skippable ?? (i => true);
            this.timeout = timeout ?? (i => StepSeconds);
            State = stepCount > 0 ? Phase.Reading : Phase.Finished;
        }

        // Вызвать один раз после подписки на StepStarted.
        public void Begin()
        {
            if (State == Phase.Reading) StartStep(true);
        }

        // Enter волонтёра: на карточке начинает попытку (и у шага-проверки), во время попытки пропускает шаг. Сразу после
        // появления карточки и начала попытки не действует: двойное нажатие не проскочит шаг. true: что-то произошло.
        public bool PressEnter()
        {
            if (State == Phase.Finished || shown < EnterGuardSeconds) return false;
            if (State != Phase.Reading) return Skip();
            StartTry();
            return true;
        }

        // dt: секунды; mechanicWorked: игра подтвердила, что механика этого шага сработала.
        public void Update(float dt, bool mechanicWorked)
        {
            shown += dt;
            switch (State)
            {
                case Phase.Reading:
                    if (AutoReadSeconds > 0f && shown >= AutoReadSeconds) StartTry();
                    break;
                case Phase.Trying:
                    tried += dt;
                    if (mechanicWorked && tried >= MinTrySeconds)
                    {
                        State = Phase.Done;
                        doneLeft = DoneShowSeconds;
                        return;
                    }
                    TimeLeft -= dt;
                    if (TimeLeft <= 0f)
                    {
                        Timeouts++;
                        StartStep(false);                       // повтор: подсказку уже читали, сразу попытка
                    }
                    break;
                case Phase.Done:
                    doneLeft -= dt;
                    if (doneLeft <= 0f) Next();
                    break;
            }
        }

        // Игра сделала часть шага (например, одну из двух сторон): неудачи забываются, а время попытки идёт заново, чтобы
        // игрока не прерывали и не звали волонтёра, пока у него получается.
        public void NoteProgress()
        {
            if (State != Phase.Trying) return;
            Timeouts = 0;
            TimeLeft = timeout(Index);
        }

        // Волонтёр пропускает шаг: сразу к следующему. Шаги-проверки (skippable == false) пропустить нельзя; вернёт false.
        public bool Skip()
        {
            if (!CanSkipNow) return false;
            Next();
            return true;
        }

        void Next()
        {
            Index++;
            Timeouts = 0;
            if (Index >= count)
            {
                State = Phase.Finished;
                return;
            }
            StartStep(true);
        }

        void StartStep(bool withReading)
        {
            State = withReading ? Phase.Reading : Phase.Trying;
            shown = 0f;
            TimeLeft = timeout(Index);
            tried = 0f;
            var handler = StepStarted;
            if (handler != null) handler(Index);
            if (!withReading) RaiseTryStarted();
        }

        // Карточку прочитали: попытка с полным временем.
        void StartTry()
        {
            State = Phase.Trying;
            shown = 0f;
            TimeLeft = timeout(Index);
            tried = 0f;
            RaiseTryStarted();
        }

        void RaiseTryStarted()
        {
            var handler = TryStarted;
            if (handler != null) handler(Index);
        }
    }
}
