using System;
using System.Globalization;
using UnityEngine;

namespace Neurotlon
{
    // Общая раскладка подписей счёта: чтобы число из нескольких цифр не переносилось на вторую строку и не «ехало».
    // Причина прежнего сдвига: у подписи IMGUI включён перенос слов, поле было впритык, «Очки  10» не влезало и
    // переносилось. Теперь поле считается по числу знаков, перенос выключен, правый край стоит на месте, а число
    // растёт влево.
    public static class NeurotlonHud
    {
        // Ширина цифры и буквы жирного шрифта относительно размера шрифта (с запасом).
        const float GlyphWidth = 0.70f;

        public static string ScoreText(int score)
        {
            return "Очки  " + score;
        }

        // Ширина поля под текст в пикселях: по числу знаков и размеру шрифта.
        public static float TextWidth(string text, float fontSize)
        {
            return text.Length * fontSize * GlyphWidth + fontSize * 0.5f;
        }

        // Поле подписи, прижатой к правому краю rightEdge: не уже, чем нужно тексту, и не уже minWidth.
        public static Rect RightAligned(float rightEdge, float top, float height, string text, float fontSize, float minWidth)
        {
            float width = Mathf.Max(minWidth, TextWidth(text, fontSize));
            return new Rect(rightEdge - width, top, width, height);
        }

        // «--debug-score 0,9,10,25,100»: список чисел для показа подписи (пусто или мусор: пустой список).
        public static int[] ParseValues(string text)
        {
            if (string.IsNullOrEmpty(text)) return new int[0];
            var values = new System.Collections.Generic.List<int>();
            foreach (string part in text.Split(','))
            {
                int value;
                if (int.TryParse(part.Trim(), NumberStyles.Integer, CultureInfo.InvariantCulture, out value)) values.Add(value);
            }
            return values.ToArray();
        }

        // Какое число из списка показывать сейчас: меняются каждые period секунд по кругу.
        public static int Cycle(int[] values, float time, float period)
        {
            if (values == null || values.Length == 0) return 0;
            int index = (int)Math.Floor(Math.Max(0f, time) / Math.Max(0.1f, period)) % values.Length;
            return values[index];
        }

        // Делит строку на две по пробелу так, чтобы длинная из частей была как можно короче. Слова не разрываются;
        // без пробела строка остаётся как есть.
        public static string SplitWords(string text)
        {
            if (string.IsNullOrEmpty(text)) return text;
            int best = -1, bestLength = int.MaxValue;
            for (int i = text.IndexOf(' '); i >= 0; i = text.IndexOf(' ', i + 1))
            {
                int length = Math.Max(i, text.Length - i - 1);
                if (length >= bestLength) continue;
                best = i;
                bestLength = length;
            }
            return best < 0 ? text : text.Substring(0, best) + "\n" + text.Substring(best + 1);
        }

        // Строки длиннее maxChars делятся по словам, пока не поместятся или не останется пробелов.
        public static string WrapWords(string text, int maxChars)
        {
            if (string.IsNullOrEmpty(text)) return text;
            var lines = text.Split('\n');
            for (int i = 0; i < lines.Length; i++)
            {
                if (lines[i].Length <= maxChars) continue;
                string split = SplitWords(lines[i]);
                if (split != lines[i]) lines[i] = WrapWords(split, maxChars);
            }
            return string.Join("\n", lines);
        }

        // Имя в поле шириной width: целиком и без разрыва слов. Сначала кегль fontSize в одну строку; если пришлось бы
        // уменьшать заметно, имя из нескольких слов идёт в две строки. measure: ширина строки при данном кегле.
        public static string FitName(string name, float width, int fontSize, Func<string, int, float> measure, out int size)
        {
            size = fontSize;
            float full = measure(name, fontSize);
            if (full <= width) return name;
            float oneLine = width / full;
            string split = SplitWords(name);
            if (oneLine < 0.85f && split != name)
            {
                float longest = 0f;
                foreach (string line in split.Split('\n')) longest = Mathf.Max(longest, measure(line, fontSize));
                float twoLines = Mathf.Min(0.85f, width / longest);
                if (twoLines > oneLine)
                {
                    size = Mathf.FloorToInt(fontSize * twoLines);
                    return split;
                }
            }
            size = Mathf.FloorToInt(fontSize * oneLine);
            return name;
        }

        // То же для подписи IMGUI: ширина меряется стилем подписи, сам стиль не меняется.
        public static void FitNameStyle(GUIStyle style, string name, float width, out string text, out int size)
        {
            int keep = style.fontSize;
            bool wrap = style.wordWrap;
            style.wordWrap = false;
            text = FitName(name, width, keep, (line, fontSize) =>
            {
                style.fontSize = fontSize;
                return style.CalcSize(new GUIContent(line)).x;
            }, out size);
            style.fontSize = keep;
            style.wordWrap = wrap;
        }

        // Стиль подписи счёта: одна строка, без переноса, без обрезки.
        public static void SingleLine(GUIStyle style)
        {
            style.wordWrap = false;
            style.clipping = TextClipping.Overflow;
        }
    }
}
