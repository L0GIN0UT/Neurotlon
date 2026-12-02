using UnityEngine;

namespace Neurotlon.Games.Football
{
    // Материалы манекена. Сборщик сцены даёт ассеты; в сцене без манекена они копируются с материала ворот.
    public struct KeeperMaterials
    {
        public Material Shirt, Shorts, Shield, Skin, Rail;

        public static readonly Color ShirtColor = new Color(1f, 0.82f, 0.06f);
        public static readonly Color ShortsColor = new Color(0.07f, 0.22f, 0.66f);
        public static readonly Color ShieldColor = new Color(0.95f, 0.95f, 0.96f);
        public static readonly Color SkinColor = new Color(0.87f, 0.64f, 0.49f);
        public static readonly Color RailColor = new Color(0.14f, 0.15f, 0.17f);

        public static KeeperMaterials CopiesOf(Material template)
        {
            return new KeeperMaterials
            {
                Shirt = Copy(template, ShirtColor),
                Shorts = Copy(template, ShortsColor),
                Shield = Copy(template, ShieldColor),
                Skin = Copy(template, SkinColor),
                Rail = Copy(template, RailColor),
            };
        }

        static Material Copy(Material template, Color color)
        {
            var m = new Material(template);
            m.SetColor("_BaseColor", color);
            m.SetTexture("_BaseMap", null);
            m.SetTexture("_BumpMap", null);
            m.DisableKeyword("_NORMALMAP");
            m.SetFloat("_Smoothness", 0.35f);
            m.SetFloat("_Metallic", 0f);
            return m;
        }
    }

    // Манекен-вратарь: плоский щит-фигура человека с поднятыми руками на низкой штанге перед воротами. Только вид:
    // отбит ли мяч, решают правила (Shot.Plan). Локальные оси: X вправо с места игрока, Y вверх, Z от игрока.
    public sealed class FootballKeeper : MonoBehaviour
    {
        const float DesignWidth = 0.72f;           // размеры, в которых нарисована фигура; под настройки она растягивается
        const float DesignHeight = 1.15f;
        const float RailY = 0.07f;
        const float BackThickness = 0.02f;
        const float FaceThickness = 0.012f;
        const float FaceZ = -0.017f;               // цветные части перед белым щитом

        [SerializeField] Transform figure;

        public Transform Figure { get { return figure; } }

        public static FootballKeeper Build(FootballTuning t, KeeperMaterials m)
        {
            var root = new GameObject("Keeper");
            root.transform.SetPositionAndRotation(
                new Vector3(FootballLayout.GoalMouth.x - t.KeeperAhead, 0f, FootballLayout.GoalMouth.z), Quaternion.Euler(0f, 90f, 0f));
            var keeper = root.AddComponent<FootballKeeper>();
            Part(root.transform, PrimitiveType.Cylinder, "Штанга", new Vector3(0f, RailY, 0f),
                new Vector3(0.045f, t.GoalHalfWidth, 0.045f), Quaternion.Euler(0f, 0f, 90f), m.Rail);
            foreach (float side in new[] { -1f, 1f })
                Box(root.transform, "Опора", side * t.GoalHalfWidth, 0.05f, 0f, 0.07f, 0.07f, 0.18f, m.Rail);

            var body = new GameObject("Фигура").transform;
            body.SetParent(root.transform, false);
            body.localScale = new Vector3(t.EffectiveKeeperWidth / DesignWidth, t.KeeperHeight / DesignHeight, 1f);
            keeper.figure = body;

            Box(body, "Каретка", 0f, 0.09f, 0f, 0.24f, 0.07f, 0.09f, m.Rail);
            Box(body, "ЩитНиз", 0f, 0.28f, 0f, DesignWidth, 0.32f, BackThickness, m.Shield);
            Box(body, "ЩитКорпус", 0f, 0.63f, 0f, 0.44f, 0.46f, BackThickness, m.Shield);
            foreach (float side in new[] { -1f, 1f })
            {
                Box(body, "Нога", side * 0.09f, 0.25f, FaceZ, 0.10f, 0.24f, FaceThickness, m.Skin);
                var shoulder = new Vector2(side * 0.15f, 0.78f);
                var hand = new Vector2(side * (DesignWidth * 0.5f - 0.065f), 1.085f);
                var elbow = Vector2.Lerp(shoulder, hand, 0.55f);
                Limb(body, "ЩитРука", shoulder, hand, 0.13f, 0f, BackThickness, m.Shield);
                Limb(body, "Рукав", shoulder, elbow, 0.095f, FaceZ, FaceThickness, m.Shirt);
                Limb(body, "Рука", elbow, hand, 0.07f, FaceZ, FaceThickness, m.Skin);
                Disc(body, "ЩитКисть", hand, 0.13f, 0f, BackThickness, m.Shield);
                Disc(body, "Кисть", hand, 0.09f, FaceZ - 0.001f, FaceThickness, m.Skin);
            }
            Box(body, "Шорты", 0f, 0.44f, FaceZ - 0.001f, 0.34f, 0.18f, FaceThickness, m.Shorts);
            Box(body, "Футболка", 0f, 0.68f, FaceZ, 0.34f, 0.31f, FaceThickness, m.Shirt);
            Box(body, "Шея", 0f, 0.86f, FaceZ, 0.08f, 0.07f, FaceThickness, m.Skin);
            Disc(body, "ЩитГолова", new Vector2(0f, 0.97f), 0.24f, 0f, BackThickness, m.Shield);
            Disc(body, "Голова", new Vector2(0f, 0.97f), 0.19f, FaceZ - 0.002f, FaceThickness, m.Skin);
            return keeper;
        }

        // Отклонение от середины ворот, м (вправо с места игрока).
        public void SetOffset(float offset)
        {
            if (figure != null) figure.localPosition = new Vector3(offset, 0f, 0f);
        }

        static void Box(Transform parent, string name, float x, float y, float z, float width, float height, float depth, Material m)
        {
            Part(parent, PrimitiveType.Cube, name, new Vector3(x, y, z), new Vector3(width, height, depth), Quaternion.identity, m);
        }

        static void Limb(Transform parent, string name, Vector2 from, Vector2 to, float width, float z, float depth, Material m)
        {
            Vector2 along = to - from;
            Vector2 middle = (from + to) * 0.5f;
            float angle = Mathf.Atan2(-along.x, along.y) * Mathf.Rad2Deg;
            Part(parent, PrimitiveType.Cube, name, new Vector3(middle.x, middle.y, z), new Vector3(width, along.magnitude, depth),
                Quaternion.Euler(0f, 0f, angle), m);
        }

        static void Disc(Transform parent, string name, Vector2 at, float diameter, float z, float depth, Material m)
        {
            Part(parent, PrimitiveType.Cylinder, name, new Vector3(at.x, at.y, z), new Vector3(diameter, depth * 0.5f, diameter),
                Quaternion.Euler(90f, 0f, 0f), m);
        }

        static void Part(Transform parent, PrimitiveType type, string name, Vector3 position, Vector3 scale, Quaternion rotation, Material m)
        {
            var go = GameObject.CreatePrimitive(type);
            go.name = name;
            go.transform.SetParent(parent, false);
            go.transform.localPosition = position;
            go.transform.localRotation = rotation;
            go.transform.localScale = scale;
            var collider = go.GetComponent<Collider>();
            if (Application.isPlaying) Destroy(collider);
            else DestroyImmediate(collider);
            go.GetComponent<MeshRenderer>().sharedMaterial = m;
        }
    }
}
