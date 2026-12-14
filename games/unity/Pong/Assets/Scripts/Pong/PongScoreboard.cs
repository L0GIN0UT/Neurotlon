using UnityEngine;
using UnityEngine.UI;

namespace Neurotlon.Games.Pong
{
    // Табло со счётом на стене арены. Собирается из UI в мировых координатах при старте:
    // имена игроков, счёт, подпись (сет, решающий мяч) и подсказка (счёт по сетам, подача). Шрифт встроенный (Liberation Sans, есть кириллица).
    public sealed class PongScoreboard : MonoBehaviour
    {
        static readonly Color PanelColor = new Color(0.03f, 0.05f, 0.10f, 1f);
        static readonly Color Cyan = new Color(0.30f, 0.90f, 1.0f);
        static readonly Color RedTeam = new Color(0.85f, 0.10f, 0.10f);
        static readonly Color BlueTeam = new Color(0.12f, 0.38f, 0.90f);

        const int NameSize = 56;
        const int ScoreSize = 120;
        const int CaptionSize = 72;
        const int HintSize = 40;
        const int NameLineChars = 14;       // длиннее: в две строки по словам
        const int CaptionLineChars = 16;
        const int HintLineChars = 24;

        // При масштабе 0,01: 10,4 x 2,2 м. Меньше рамки на стене (11 x 2,4 м), чтобы рамка обрамляла табло.
        [SerializeField] Vector2 sizePixels = new Vector2(1040f, 220f);

        Text leftName, rightName, leftScore, rightScore, caption, hint;
        Font font;

        void Awake()
        {
            font = Resources.GetBuiltinResource<Font>("LegacyRuntime.ttf");
            var rect = (RectTransform)transform;
            Vector3 position = rect.position;      // Canvas при создании может сбросить положение
            Quaternion rotation = rect.rotation;
            var canvas = gameObject.GetComponent<Canvas>();
            if (canvas == null) canvas = gameObject.AddComponent<Canvas>();
            canvas.renderMode = RenderMode.WorldSpace;
            rect.sizeDelta = sizePixels;
            rect.localScale = Vector3.one * 0.01f;
            rect.position = position;
            rect.rotation = rotation;
            Build(rect);
        }

        public void Show(string left, string right, string scoreLeft, string scoreRight, string captionText, string hintText)
        {
            string hintLines = NeurotlonHud.WrapWords(hintText, HintLineChars);
            FitCentre(hintLines);
            Fit(leftName, NeurotlonHud.WrapWords(left, NameLineChars), NameSize);
            Fit(rightName, NeurotlonHud.WrapWords(right, NameLineChars), NameSize);
            Fit(leftScore, scoreLeft, ScoreSize);
            Fit(rightScore, scoreRight, ScoreSize);
            Fit(caption, NeurotlonHud.WrapWords(captionText, CaptionLineChars), CaptionSize);
            Fit(hint, hintLines, HintSize);
        }

        // Самый крупный кегль не больше maxSize, при котором строки помещаются в поле без переносов движка: слова не
        // разрываются, а надписи не налезают друг на друга.
        static void Fit(Text label, string text, int maxSize)
        {
            label.text = text;
            label.fontSize = maxSize;
            if (string.IsNullOrEmpty(text)) return;
            Rect box = label.rectTransform.rect;
            float scale = Mathf.Min(1f, box.width / label.preferredWidth, box.height / label.preferredHeight);
            label.fontSize = Mathf.Max(1, Mathf.FloorToInt(maxSize * scale));
            // ширина знаков округляется по кеглю: добираем, пока строка не войдёт
            while (label.fontSize > 1 && label.preferredWidth > box.width) label.fontSize--;
        }

        // Центр табло делится по числу строк подсказки: без неё подпись занимает всю высоту, с тремя и четырьмя строками
        // подсказке остаётся большая часть.
        void FitCentre(string hintText)
        {
            int lines = string.IsNullOrEmpty(hintText) ? 0 : hintText.Split('\n').Length;
            float split = lines == 0 ? 0.02f : Mathf.Min(0.66f, 0.05f + 0.18f * lines);
            var captionRect = caption.rectTransform;
            captionRect.anchorMin = new Vector2(captionRect.anchorMin.x, split);
            var hintRect = hint.rectTransform;
            hintRect.anchorMax = new Vector2(hintRect.anchorMax.x, split);
        }

        void Build(RectTransform root)
        {
            Panel(root, "Фон", 0f, 0f, 1f, 1f, PanelColor);
            // цвет команды: широкая полоса у края и узкая линия под именем
            Panel(root, "ПолосаСлева", 0f, 0f, 0.025f, 1f, RedTeam);
            Panel(root, "ПолосаСправа", 0.975f, 0f, 1f, 1f, BlueTeam);
            Panel(root, "ЛинияСлева", 0.045f, 0.62f, 0.32f, 0.635f, RedTeam);
            Panel(root, "ЛинияСправа", 0.68f, 0.62f, 0.955f, 0.635f, BlueTeam);
            // игроки: имя сверху, счёт крупно под ним, по одной оси
            leftName = Label(root, "ИмяСлева", 0.045f, 0.65f, 0.32f, 0.98f, NameSize, TextAnchor.MiddleCenter, Color.white, FontStyle.Bold);
            rightName = Label(root, "ИмяСправа", 0.68f, 0.65f, 0.955f, 0.98f, NameSize, TextAnchor.MiddleCenter, Color.white, FontStyle.Bold);
            // цифры счёта поменьше и с воздухом вокруг, чтобы не сливались с именем и линией под ним
            leftScore = Label(root, "СчётСлева", 0.045f, 0.04f, 0.32f, 0.60f, ScoreSize, TextAnchor.MiddleCenter, Color.white, FontStyle.Bold);
            rightScore = Label(root, "СчётСправа", 0.68f, 0.04f, 0.955f, 0.60f, ScoreSize, TextAnchor.MiddleCenter, Color.white, FontStyle.Bold);
            // центр: режим игры («ДО 5», «СЕТ 2», «РЕШАЮЩИЙ МЯЧ»…) и подсказка (счёт по сетам, чья подача)
            caption = Label(root, "Надпись", 0.33f, 0.42f, 0.67f, 0.98f, CaptionSize, TextAnchor.MiddleCenter, Cyan, FontStyle.Bold);
            hint = Label(root, "Подсказка", 0.33f, 0.02f, 0.67f, 0.42f, HintSize, TextAnchor.MiddleCenter, new Color(0.72f, 0.78f, 0.88f), FontStyle.Normal);
            hint.lineSpacing = 0.9f;
        }

        static Image Panel(RectTransform parent, string name, float x0, float y0, float x1, float y1, Color color)
        {
            var go = new GameObject(name, typeof(RectTransform), typeof(Image));
            go.layer = parent.gameObject.layer;
            var rt = (RectTransform)go.transform;
            rt.SetParent(parent, false);
            rt.anchorMin = new Vector2(x0, y0);
            rt.anchorMax = new Vector2(x1, y1);
            rt.offsetMin = Vector2.zero;
            rt.offsetMax = Vector2.zero;
            var image = go.GetComponent<Image>();
            image.color = color;
            image.raycastTarget = false;
            return image;
        }

        Text Label(RectTransform parent, string name, float x0, float y0, float x1, float y1, int size,
            TextAnchor anchor, Color color, FontStyle style)
        {
            var go = new GameObject(name, typeof(RectTransform), typeof(Text));
            go.layer = parent.gameObject.layer;
            var rt = (RectTransform)go.transform;
            rt.SetParent(parent, false);
            rt.anchorMin = new Vector2(x0, y0);
            rt.anchorMax = new Vector2(x1, y1);
            rt.offsetMin = Vector2.zero;
            rt.offsetMax = Vector2.zero;
            var text = go.GetComponent<Text>();
            text.font = font;
            text.fontSize = size;
            text.fontStyle = style;
            text.alignment = anchor;
            text.color = color;
            text.horizontalOverflow = HorizontalWrapMode.Overflow;     // переносы и кегль задаёт Fit
            text.verticalOverflow = VerticalWrapMode.Overflow;
            text.raycastTarget = false;
            return text;
        }
    }
}
