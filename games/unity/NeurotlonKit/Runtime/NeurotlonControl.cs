namespace Neurotlon
{
    // Когда управление игрока действует. Без Unity: тестируется отдельно. Правило одно на все игры:
    //  - действует в попытке шага обучения (после Enter), в пробе и в игре;
    //  - не действует при подключении, на карточке шага, пока показано «Готово», в отсчёте, на паузе (потеря датчика,
    //    подтверждение прерывания), после конца игры и в переходах самой игры (NeurotlonGame.InGameTransition).
    // Пока не действует, игры не двигают и не бросают, а накопленные рывки выбрасываются (Sync).
    public sealed class NeurotlonControl
    {
        NeurotlonGame.Stage stage;
        int step;
        bool allowed;

        // tutorialPhase имеет значение только на этапе Tutorial; transition: у игры идёт свой переход.
        public static bool Allows(NeurotlonGame.Stage stage, NeurotlonTutorial.Phase tutorialPhase, bool transition)
        {
            if (transition) return false;
            if (stage == NeurotlonGame.Stage.Tutorial) return tutorialPhase == NeurotlonTutorial.Phase.Trying;
            return stage == NeurotlonGame.Stage.Trial || stage == NeurotlonGame.Stage.Playing;
        }

        // Звать перед тем, как игра читает управление, и в конце кадра. true: накопленное надо выбросить. Это каждый кадр,
        // пока управление не действует, первый кадр после этого и первый кадр нового этапа или шага обучения: после
        // разрешения нужен новый рывок.
        public bool Sync(NeurotlonGame.Stage nextStage, int tutorialStep, bool nextAllowed)
        {
            bool drop = !nextAllowed || !allowed || nextStage != stage || tutorialStep != step;
            stage = nextStage;
            step = tutorialStep;
            allowed = nextAllowed;
            return drop;
        }
    }
}
