using System.Collections.Generic;
using UnityEngine;

namespace Neurotlon.Games.Football
{
    // Вид стрелок: плоские уголки с тёмной обводкой чуть над травой. Создаётся кодом, в сцене ничего нет.
    public sealed class FootballAimView : MonoBehaviour
    {
        const float Height = FootballLayout.GrassSurface + 0.035f;   // над травой и полозком манекена, без z-спора
        const float HalfWidth = 0.19f;
        const float Edge = 0.03f;                                    // толщина обводки

        static readonly Color White = new Color(1f, 1f, 1f, 1f);
        static readonly Color Red = new Color(1f, 0.10f, 0.08f, 1f);
        static readonly Color Dark = new Color(0.02f, 0.03f, 0.07f, 0.95f);

        readonly List<MeshFilter> arrows = new List<MeshFilter>();
        Material material;
        Mesh white, red;

        public static FootballAimView Build(Transform parent)
        {
            var go = new GameObject("СтрелкиУдара");
            go.transform.SetParent(parent, false);
            var view = go.AddComponent<FootballAimView>();
            // Sprites/Default входит в любую сборку: цвет из вершин, без света и записи глубины
            view.material = new Material(Shader.Find("Sprites/Default"));
            view.white = ArrowMesh(White);
            view.red = ArrowMesh(Red);
            return view;
        }

        public void Show(IList<AimArrow> planned)
        {
            while (arrows.Count < planned.Count) arrows.Add(NewArrow());
            for (int i = 0; i < arrows.Count; i++)
            {
                bool used = i < planned.Count;
                if (arrows[i].gameObject.activeSelf != used) arrows[i].gameObject.SetActive(used);
                if (!used) continue;
                arrows[i].transform.SetPositionAndRotation(FootballAim.Point(planned[i].Tail, Height), Quaternion.Euler(0f, 90f, 0f));
                arrows[i].sharedMesh = planned[i].Blocked ? red : white;
            }
        }

        MeshFilter NewArrow()
        {
            var go = new GameObject("Стрелка");
            go.transform.SetParent(transform, false);
            var filter = go.AddComponent<MeshFilter>();
            var renderer = go.AddComponent<MeshRenderer>();
            renderer.sharedMaterial = material;
            renderer.shadowCastingMode = UnityEngine.Rendering.ShadowCastingMode.Off;
            renderer.receiveShadows = false;
            return filter;
        }

        // Уголок острием по +Z от начала координат (хвоста). Сначала обводка, поверх неё середина: порядок треугольников
        // и есть порядок рисования.
        static Mesh ArrowMesh(Color fill)
        {
            float l = FootballAim.ArrowLength, w = HalfWidth, e = Edge;
            var vertices = new List<Vector3>();
            var colors = new List<Color>();
            var triangles = new List<int>();
            Chevron(vertices, colors, triangles, Dark.linear, new[]
            {
                new Vector2(0f, l + e * 1.5f), new Vector2(w + e, l * 0.45f + e * 0.5f), new Vector2(w + e, -e * 1.5f),
                new Vector2(0f, l * 0.5f - e * 1.5f), new Vector2(-w - e, -e * 1.5f), new Vector2(-w - e, l * 0.45f + e * 0.5f),
            });
            Chevron(vertices, colors, triangles, fill.linear, new[]
            {
                new Vector2(0f, l), new Vector2(w, l * 0.45f), new Vector2(w, 0f),
                new Vector2(0f, l * 0.5f), new Vector2(-w, 0f), new Vector2(-w, l * 0.45f),
            });
            var mesh = new Mesh { name = "AimArrow" };
            mesh.SetVertices(vertices);
            mesh.SetColors(colors);
            mesh.SetUVs(0, new Vector2[vertices.Count]);
            mesh.SetTriangles(triangles, 0);
            mesh.RecalculateBounds();
            return mesh;
        }

        // Шесть точек: острие, правое плечо, правый хвост, вырез, левый хвост, левое плечо.
        static void Chevron(List<Vector3> vertices, List<Color> colors, List<int> triangles, Color color, Vector2[] points)
        {
            int start = vertices.Count;
            foreach (var p in points)
            {
                vertices.Add(new Vector3(p.x, 0f, p.y));
                colors.Add(color);
            }
            foreach (int i in new[] { 0, 1, 3, 1, 2, 3, 0, 3, 5, 3, 4, 5 }) triangles.Add(start + i);
        }
    }
}
