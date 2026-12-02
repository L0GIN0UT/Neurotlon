using UnityEngine;

namespace Neurotlon.Games.Football
{
    // Где что стоит на поле (мир Unity: X вправо, Y вверх, Z вдоль поля вперёд). Те же числа использует сборщик сцены.
    // Поле 48 × 30 м; станции разнесены, камера на каждом элементе встаёт сзади мяча.
    public static class FootballLayout
    {
        public const float FieldWidth = 48f;
        public const float FieldDepth = 30f;

        public static readonly Vector3 SnakeBall = new Vector3(0f, 0f, -10f);       // старт змейки (конусы по X = 0)
        public static readonly Vector3 GateBall = new Vector3(6f, 0f, 2f);          // отметка удара по воротам
        public static readonly Vector3 GoalMouth = new Vector3(9.5f, 0f, 2f);       // проём ворот (смотрят в −X)
        public const float GoalLineGap = 0.13f;                                     // докуда доходит центр мяча в полёте: чуть перед проёмом
        public const float BallRadius = 0.11f;
        public const float GrassSurface = 0.025f;                                   // верх травы: конусы и другие тела ложатся на эту высоту, а не тонут в траве
    }
}
