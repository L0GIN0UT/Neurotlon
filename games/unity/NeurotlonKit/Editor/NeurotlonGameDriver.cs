using System;
using System.Collections.Generic;
using System.Globalization;
using System.Reflection;
using UnityEngine;

namespace Neurotlon.Kit.Editor
{
    // Для тестов EditMode: ведёт настоящую игру по кадрам без сцены, клавиатуры и сокета. Зовёт те же методы этапов, что и
    // NeurotlonGame.Update, а сигналы и события подаёт строками моста. Всё скрытое берётся отражением.
    public sealed class NeurotlonGameDriver
    {
        public const float Dt = 0.02f;
        const BindingFlags All = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly;

        readonly NeurotlonGame game;
        readonly Dictionary<string, float> levels = new Dictionary<string, float>();
        readonly Dictionary<string, int> seqs = new Dictionary<string, int>();
        double now;
        long time;

        public NeurotlonBridge Bridge { get; private set; }

        // Глаза закрыты в отсчётах eeg.
        public bool EyesClosed { get; set; }

        public NeurotlonGameDriver(NeurotlonGame game, string launchJson)
        {
            this.game = game;
            var launch = NeurotlonLaunch.Parse(launchJson);
            Bridge = new NeurotlonBridge("127.0.0.1", 0, () => now);
            Set("connected", true, Bridge);
            string signals = "";
            foreach (var signal in launch.Signals)
            {
                levels[signal] = 0f;
                signals += (signals.Length > 0 ? "," : "") + "{\"name\":\"" + signal + "\",\"state\":\"connected\"}";
            }
            Bridge.ApplyLine("{\"type\":\"hello\",\"protocol\":1,\"signals\":[" + signals + "],\"features\":[\"burst\",\"eyes_closed\"]}");
            Set("<Launch>k__BackingField", launch);
            Set("<Bridge>k__BackingField", Bridge);
            Set("<TimeLeft>k__BackingField", (float)launch.DurationSeconds);          // то, что делает Start()
            Set("countdownLeft", NeurotlonGame.CountdownSeconds);
            Call("OnLaunchLoaded");
        }

        public NeurotlonGame.Stage Stage
        {
            get { return game.CurrentStage; }
            set { Set("<CurrentStage>k__BackingField", value); }
        }

        public NeurotlonTutorial Tutorial { get { return (NeurotlonTutorial)Field(typeof(NeurotlonGame), "tutorial").GetValue(game); } }

        public void Level(string signal, float value)
        {
            levels[signal] = value;
        }

        public void Levels(float value)
        {
            foreach (var signal in new List<string>(levels.Keys)) levels[signal] = value;
        }

        // Резкое сокращение: событие burst приходит сейчас.
        public void Burst(string signal)
        {
            int seq;
            seqs.TryGetValue(signal, out seq);
            seqs[signal] = ++seq;
            Bridge.ApplyLine("{\"type\":\"burst\",\"signal\":\"" + signal + "\",\"t_ms\":" + time + ",\"seq\":" + seq + "}");
        }

        public void BeginTutorial()
        {
            Call("BeginTutorial");
            SyncControl();
        }

        // Один кадр текущего этапа. На паузе и после конца игры игровые методы не зовутся.
        public void Frame()
        {
            now += Dt;
            time += (long)(Dt * 1000f);
            string readings = "";
            foreach (var pair in levels)
            {
                readings += (readings.Length > 0 ? "," : "") + "\"" + pair.Key + "\":{\"value\":"
                    + pair.Value.ToString(CultureInfo.InvariantCulture) + ",\"valid\":true"
                    + (pair.Key == NeurotlonProtocol.SignalEeg && EyesClosed ? ",\"eyes_closed\":true" : "") + "}";
            }
            Bridge.ApplyLine("{\"type\":\"sample\",\"t_ms\":" + time + ",\"signals\":{" + readings + "}}");
            switch (Stage)
            {
                case NeurotlonGame.Stage.Tutorial: Call("TickTutorial", Dt); break;
                case NeurotlonGame.Stage.Trial: Call("TickTrial", Dt); break;
                case NeurotlonGame.Stage.Countdown: Call("TickCountdown", Dt); break;
                case NeurotlonGame.Stage.Playing: Call("TickPlaying", Dt); break;
            }
            SyncControl();
        }

        public void Run(float seconds)
        {
            for (int i = 0; i < Mathf.RoundToInt(seconds / Dt); i++) Frame();
        }

        // Enter волонтёра на карточке шага: сначала проходит защита от двойного нажатия.
        public void StartStep()
        {
            Run(NeurotlonTutorial.EnterGuardSeconds + Dt);
            if (!Tutorial.PressEnter()) throw new InvalidOperationException("Enter не принят");
        }

        // «Готово»: механика шага засчитана.
        public void CompleteStep()
        {
            Tutorial.Update(Dt, true);
            if (Tutorial.State != NeurotlonTutorial.Phase.Done) throw new InvalidOperationException("шаг не засчитан");
        }

        public void SyncControl()
        {
            Call("SyncControl");
        }

        public object Get(string field)
        {
            return Field(game.GetType(), field).GetValue(game);
        }

        public T Get<T>(string field)
        {
            return (T)Get(field);
        }

        public void Set(string field, object value)
        {
            Set(field, value, game);
        }

        public object Call(string method, params object[] args)
        {
            for (var type = game.GetType(); type != null; type = type.BaseType)
            {
                var found = type.GetMethod(method, All);
                if (found != null) return found.Invoke(game, args);
            }
            throw new MissingMethodException(game.GetType().Name, method);
        }

        static void Set(string field, object value, object target)
        {
            Field(target.GetType(), field).SetValue(target, value);
        }

        static FieldInfo Field(Type type, string name)
        {
            for (; type != null; type = type.BaseType)
            {
                var found = type.GetField(name, All);
                if (found != null) return found;
            }
            throw new MissingFieldException(name);
        }
    }
}
