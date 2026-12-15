using System.Collections.Generic;
using UnityEngine;

namespace Neurotlon.Games.Football
{
    // Стрелка пути: от хвоста до острия, м пути мяча от отметки.
    public struct AimArrow
    {
        public float Tail, Tip;
        public bool Blocked;            // дальше этого места мяч сейчас не пройдёт: стоит манекен
    }

    // Предполагаемый путь мяча перед ударом. Прямая та же, по которой летит мяч (Point), касание манекена то же, что и в
    // ударе (Shot.FindContact). Сила и ход манекена не предсказываются: берётся его место сейчас и мяч на траве.
    // На удар и очки не влияет.
    public static class FootballAim
    {
        public const float ArrowLength = 0.28f;
        public const float ArrowPitch = 0.4f;
        const float StartClearance = 0.22f;         // от отметки: ближе лежит сам мяч
        const float EndClearance = 0.06f;           // острие последней стрелки не заходит за линию ворот

        // Центр мяча на пути travelled от отметки на высоте height: всегда прямо в середину ворот.
        public static Vector3 Point(float travelled, float height)
        {
            return new Vector3(FootballLayout.GateBall.x + travelled, height, FootballLayout.GateBall.z);
        }

        public static bool Blocked(FootballTuning t, float keeperOffset)
        {
            float distance;
            KeeperContact contact;
            return Shot.FindContact(t, s => keeperOffset, s => t.BallRadius, out distance, out contact);
        }

        // Стрелки кадра, по порядку от мяча. Пусто, если удара не ждут: управление не действует или элемент не ворота
        // в ожидании удара.
        public static void Plan(FootballTuning t, IElement current, bool controlAllowed, float keeperOffset, List<AimArrow> into)
        {
            into.Clear();
            if (!controlAllowed || !(current is GatesElement) || !current.ReadyForStrike) return;
            bool blocked = Blocked(t, keeperOffset);
            float last = FootballLayout.GoalMouth.x - FootballLayout.GateBall.x - EndClearance;
            int count = 1 + Mathf.FloorToInt((last - ArrowLength - StartClearance) / ArrowPitch);
            for (int i = count - 1; i >= 0; i--)
            {
                float tip = last - i * ArrowPitch;
                into.Add(new AimArrow { Tip = tip, Tail = tip - ArrowLength, Blocked = blocked && tip >= t.KeeperDistance });
            }
        }
    }
}
