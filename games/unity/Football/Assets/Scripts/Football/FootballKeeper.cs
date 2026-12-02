using UnityEngine;

namespace Neurotlon.Games.Football
{
    // Материалы манекена: ассеты FB_Keeper*, их создаёт сборщик сцены.
    public struct KeeperMaterials
    {
        public Material Print;          // картинка футболиста с прозрачным фоном (make_keeper.py)
        public Material Rail;
    }

    // Манекен-вратарь: плоский щит с нарисованным футболистом на полозке в траве перед воротами. Здесь только вид: обо что
    // бьётся мяч, задаёт силуэт KeeperShape, по нему же вырезана картинка. Локальные оси: X вправо с места игрока,
    // Y вверх, Z от игрока.
    public sealed class FootballKeeper : MonoBehaviour
    {
        const float RailHeight = 0.012f;            // полозок лежит в траве: мяч катится поверх

        [SerializeField] Transform figure;

        public Transform Figure { get { return figure; } }

        public static FootballKeeper Build(FootballTuning t, KeeperMaterials m, Mesh board = null)
        {
            var root = new GameObject("Keeper");
            root.transform.SetPositionAndRotation(
                new Vector3(FootballLayout.GoalMouth.x - t.KeeperAhead, 0f, FootballLayout.GoalMouth.z), Quaternion.Euler(0f, 90f, 0f));
            var keeper = root.AddComponent<FootballKeeper>();
            Rail(root.transform, new Vector3(0f, FootballLayout.GrassSurface, 0f), new Vector3(t.GoalHalfWidth * 2f, RailHeight, 0.07f), m.Rail);

            var body = new GameObject("Фигура").transform;
            body.SetParent(root.transform, false);
            body.localScale = new Vector3(t.EffectiveKeeperWidth / KeeperShape.DesignWidth, t.KeeperHeight / KeeperShape.DesignHeight, 1f);
            keeper.figure = body;

            var shield = new GameObject("Щит");
            shield.transform.SetParent(body, false);
            shield.AddComponent<MeshFilter>().sharedMesh = board != null ? board : BoardMesh();
            shield.AddComponent<MeshRenderer>().sharedMaterial = m.Print;
            return keeper;
        }

        // Прямоугольник по размерам силуэта, лицом к игроку; форму щита вырезает прозрачность картинки.
        public static Mesh BoardMesh()
        {
            float w = KeeperShape.DesignWidth * 0.5f, h = KeeperShape.DesignHeight;
            var mesh = new Mesh { name = "KeeperBoard" };
            mesh.vertices = new[] { new Vector3(-w, 0f, 0f), new Vector3(-w, h, 0f), new Vector3(w, h, 0f), new Vector3(w, 0f, 0f) };
            mesh.uv = new[] { new Vector2(0f, 0f), new Vector2(0f, 1f), new Vector2(1f, 1f), new Vector2(1f, 0f) };
            mesh.normals = new[] { Vector3.back, Vector3.back, Vector3.back, Vector3.back };
            mesh.triangles = new[] { 0, 1, 2, 0, 2, 3 };
            mesh.RecalculateBounds();
            mesh.RecalculateTangents();
            return mesh;
        }

        // Отклонение от середины ворот, м (вправо с места игрока).
        public void SetOffset(float offset)
        {
            if (figure != null) figure.localPosition = new Vector3(offset, 0f, 0f);
        }

        static void Rail(Transform parent, Vector3 position, Vector3 scale, Material m)
        {
            var go = GameObject.CreatePrimitive(PrimitiveType.Cube);
            go.name = "Полозок";
            go.transform.SetParent(parent, false);
            go.transform.localPosition = position;
            go.transform.localScale = scale;
            var collider = go.GetComponent<Collider>();
            if (Application.isPlaying) Destroy(collider);
            else DestroyImmediate(collider);
            go.GetComponent<MeshRenderer>().sharedMaterial = m;
        }
    }

    // Щит твёрдый для любого мяча в мире: летящего от удара, лежащего и выкатывающегося из ворот. Мяч двигает код (без
    // Rigidbody), поэтому касание считается по тому же силуэту KeeperShape, с учётом хода самого манекена.
    public static class KeeperCollision
    {
        // Нормаль касания в мире: вдоль полёта это +X, вправо с места игрока это −Z.
        public static Vector3 Normal(KeeperContact c)
        {
            return new Vector3(c.D, c.Y, -c.X);
        }

        // Отскок от идущего щита. offsetVelocity: скорость манекена вправо с места игрока, м/с. into: скорость сближения
        // до удара (0 и меньше: мяч уже уходит, скорость не меняется).
        public static Vector3 Bounce(Vector3 velocity, Vector3 normal, float offsetVelocity, float restitution, out float into)
        {
            var wall = new Vector3(0f, 0f, -offsetVelocity);
            Vector3 relative = velocity - wall;
            into = -Vector3.Dot(relative, normal);
            if (into > 0f) relative += normal * ((1f + restitution) * into);
            return relative + wall;
        }

        // Вытолкнуть мяч из щита и отразить скорость. false: мяч щита не касается.
        public static bool Resolve(FootballTuning t, float offset, float offsetVelocity, float restitution, ref Vector3 position,
            ref Vector3 velocity, out float into)
        {
            into = 0f;
            float plane = FootballLayout.GateBall.x + t.KeeperPlaneDistance;
            float x = -(position.z - FootballLayout.GoalMouth.z) - offset;
            KeeperContact contact;
            if (!KeeperShape.Touches(t, x, position.y, position.x - plane, out contact)) return false;
            Vector3 normal = Normal(contact);
            position += normal * contact.Depth;
            position.y = Mathf.Max(position.y, t.BallRadius);
            velocity = Bounce(velocity, normal, offsetVelocity, restitution, out into);
            return true;
        }
    }
}
