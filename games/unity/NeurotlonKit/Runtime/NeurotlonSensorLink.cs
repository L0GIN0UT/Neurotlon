using System;
using System.Collections.Generic;

namespace Neurotlon
{
    // Замечания о потоке датчиков из сообщений sensor (shared/bridge-protocol.md, «Качество потока ЭМГ») и строка
    // игроку о датчиках мышцы. Чистый C# без Unity. Игру замечания не прерывают.
    // Плохо: bad, flat, rail. Хорошо снова: ok, poor (только предупреждение) или поля нет. recovering (мост сам
    // восстанавливает связь) прежнюю оценку не меняет. gave_up действует, пока его повторяет очередной sensor.
    public sealed class NeurotlonSensorLink
    {
        readonly HashSet<string> bad = new HashSet<string>();
        readonly HashSet<string> gaveUp = new HashSet<string>();

        public void Apply(string signal, string quality, bool gave)
        {
            if (gave) gaveUp.Add(signal);
            else gaveUp.Remove(signal);
            switch (quality)
            {
                case NeurotlonProtocol.LinkQualityBad:
                case NeurotlonProtocol.LinkQualityFlat:
                case NeurotlonProtocol.LinkQualityRail:
                    bad.Add(signal);
                    break;
                case null:
                case "":
                case NeurotlonProtocol.LinkQualityOk:
                case NeurotlonProtocol.LinkQualityPoor:
                    bad.Remove(signal);
                    break;
            }
        }

        // Новое подключение или обрыв связи с мостом: прежние замечания недействительны.
        public void Clear()
        {
            bad.Clear();
            gaveUp.Clear();
        }

        // Строка о датчиках мышцы из signals (eeg не считается) или null. Отказ восстановления важнее плохого сигнала.
        public string Warning(string[] signals)
        {
            Predicate<HashSet<string>> anyMuscle = set => Array.Exists(signals,
                name => name != NeurotlonProtocol.SignalEeg && set.Contains(name));
            if (anyMuscle(gaveUp)) return NeurotlonTexts.MuscleLinkGaveUp;
            return anyMuscle(bad) ? NeurotlonTexts.MuscleSignalBad : null;
        }
    }
}
