using System;

namespace Neurotlon
{
    // Источник рывка с силой: бросок в дартсе, удар в футболе. Игры зависят от этого интерфейса, а не от реализации.
    public interface IStrikeSource
    {
        // Звать каждый кадр. ready: игра готова принять рывок сейчас; не готова: накопленное выбрасывается.
        // Возвращает силу 0..1 один раз на рывок, не раньше чем он обработан; иначе null.
        float? Poll(float dt, bool ready);

        // Сколько секунд прошло от рывка до того, как Poll отдал последнюю силу.
        float LagSeconds { get; }
    }

    // Что игра делает с силой рывка. Чистые функции.
    public static class NeurotlonStrike
    {
        public const float ReachForce = 0.45f;          // с этой силы бросок долетает, удар докатывается; то же число, что STRIKE_REACH в web
        public const float DefaultOnLevel = 0.25f;      // мост без burst: рывок это подъём уровня до этого порога
        public const float DefaultOffLevel = 0.2f;      // после того как уровень опускался до этого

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
