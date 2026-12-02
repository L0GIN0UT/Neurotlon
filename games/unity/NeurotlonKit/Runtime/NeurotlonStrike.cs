using System;

namespace Neurotlon
{
    // Источник рывка с силой: бросок в дартсе, удар в футболе. Игры зависят от этого интерфейса, а не от реализации.
    public interface IStrikeSource
    {
        // Звать каждый кадр. ready: игра готова принять рывок сейчас; не готова: накопленное выбрасывается.
        // Возвращает силу 0..1 один раз на рывок, не раньше чем он обработан; иначе null.
        float? Poll(float dt, bool ready);
    }

    // Что игра делает с силой рывка. Чистые функции.
    public static class NeurotlonStrike
    {
        public const float DefaultMinForce = 0.25f;     // порог по умолчанию; игры держат свой в настройках

        // Рывок достаточно сильный, чтобы засчитать бросок или удар.
        public static bool Reaches(float force, float min)
        {
            return force >= min;
        }

        // Сила сверх порога, растянутая на 0..1: на пороге 0, при максимуме 1.
        public static float Power01(float force, float min)
        {
            if (min >= 1f) return force >= min ? 1f : 0f;
            return Math.Max(0f, Math.Min(1f, (force - min) / (1f - min)));
        }
    }
}
