using System;
using System.IO;
using System.Text.RegularExpressions;
using UnityEngine;

namespace Neurotlon
{
    // Поля называются так же, как в shared/game-launch.schema.json (snake_case): так работает JsonUtility.
    [Serializable]
    public class LaunchParticipant
    {
        public string code;
        public string display_name;
        public string side;
    }

    [Serializable]
    public class LaunchBridge
    {
        public string host;
        public int port;
    }

    // Настройки правил всех дисциплин. 0 (у дробных reach_force, circle_hold_s и circle_expand_s NaN): поле не передано, действует значение по умолчанию.
    [Serializable]
    public class LaunchRules
    {
        public int points_to_win; // понг
        public int sets; // понг
        public int throws; // дартс
        public int goal_balls; // футбол
        public int element_limit_s; // футбол
        public bool single_sensor; // футбол
        public float reach_force = float.NaN; // дартс и футбол; 0 тоже значение, поэтому «не передано» это NaN
        public float circle_hold_s = float.NaN; // дартс; 0 тоже значение
        public float circle_expand_s = float.NaN; // дартс
    }

    [Serializable]
    public class LaunchFile
    {
        public int protocol;
        public string session_id;
        public string discipline;
        public int duration_s;
        public int max_points; // 0: лимита нет (поле не передано)
        public LaunchParticipant[] participants;
        public LaunchBridge bridge;
        public string result_path;
        public string language;
        public bool fullscreen;
        public string[] signals; // null или пусто: набор дисциплины по умолчанию
        public LaunchRules rules;
    }

    public class NeurotlonLaunchException : Exception
    {
        public NeurotlonLaunchException(string message) : base(message) { }
    }

    // launch.json, разобранный и проверенный. Путь лаунчер передаёт как `--launch <путь>`.
    public class NeurotlonLaunch
    {
        public const string LaunchEnv = "NEUROTLON_LAUNCH";

        static readonly Regex CodePattern = new Regex("^NT(0[1-9]|[1-9][0-9])$");
        // JsonUtility превращает не число (null, true, строка, объект) в 0 или разбирает строку: смотрим на сам текст
        static readonly Regex ReachForceNotNumber = NotNumber("reach_force");
        static readonly Regex CircleHoldNotNumber = NotNumber("circle_hold_s");
        static readonly Regex CircleExpandNotNumber = NotNumber("circle_expand_s");

        static Regex NotNumber(string field)
        {
            return new Regex("\"" + field + @"""\s*:\s*[^-0-9\s]");
        }

        public LaunchFile Data { get; private set; }

        public string SessionId { get { return Data.session_id; } }
        public string Discipline { get { return Data.discipline; } }
        public int DurationSeconds { get { return Data.duration_s; } }
        // Лимит очков за секцию (дартс, футбол); 0, если лимита нет.
        public int MaxPoints { get { return Data.max_points; } }
        public LaunchParticipant[] Participants { get { return Data.participants; } }
        public string BridgeHost { get { return Data.bridge.host; } }
        public int BridgePort { get { return Data.bridge.port; } }
        public string ResultPath { get { return Data.result_path; } }
        public bool Fullscreen { get { return Data.fullscreen; } }
        public bool IsPong { get { return Data.discipline == NeurotlonProtocol.DisciplinePong; } }
        public bool IsFootball { get { return Data.discipline == NeurotlonProtocol.DisciplineFootball; } }

        // Сигналы моста, которыми игра пользуется: по ним идут все проверки кита (подключение, калибровка, потеря датчика).
        // Берутся из launch.signals, без поля действует набор дисциплины. Футбол управляется только мышцами: два датчика
        // (emg_left, emg_right) или один (emg), eeg из старого набора не нужен. rules.single_sensor на это не влияет:
        // signals главнее, а без emg_left и emg_right датчик и так один.
        public string[] Signals
        {
            get
            {
                if (!IsFootball) return NeurotlonProtocol.SignalsFor(Data.discipline);
                bool two = Data.signals != null && Array.IndexOf(Data.signals, NeurotlonProtocol.SignalEmgLeft) >= 0;
                return two
                    ? new[] { NeurotlonProtocol.SignalEmgLeft, NeurotlonProtocol.SignalEmgRight }
                    : new[] { NeurotlonProtocol.SignalEmg };
            }
        }

        // Настройки правил из launch.rules; нет поля, 0 или значение вне границ: значение по умолчанию.
        public int PongPointsToWin
        {
            get
            {
                return Odd(Rules.points_to_win, NeurotlonProtocol.PongPointsToWinMin, NeurotlonProtocol.PongPointsToWinMax,
                    NeurotlonProtocol.PongPointsToWinDefault);
            }
        }

        public int PongSets
        {
            get { return Odd(Rules.sets, NeurotlonProtocol.PongSetsMin, NeurotlonProtocol.PongSetsMax, NeurotlonProtocol.PongSetsDefault); }
        }

        // Передана ли хоть одна настройка матча понга (тогда служебные параметры запуска не действуют).
        public bool HasPongRules { get { return Rules.points_to_win != 0 || Rules.sets != 0; } }

        public int DartsThrows
        {
            get { return InRange(Rules.throws, NeurotlonProtocol.DartsThrowsMin, NeurotlonProtocol.DartsThrowsMax, NeurotlonProtocol.DartsThrowsDefault); }
        }

        public int FootballGoalBalls
        {
            get
            {
                return InRange(Rules.goal_balls, NeurotlonProtocol.FootballGoalBallsMin, NeurotlonProtocol.FootballGoalBallsMax,
                    NeurotlonProtocol.FootballGoalBallsDefault);
            }
        }

        public int FootballElementLimitSeconds
        {
            get
            {
                return InRange(Rules.element_limit_s, NeurotlonProtocol.FootballElementLimitMinSeconds,
                    NeurotlonProtocol.FootballElementLimitMaxSeconds, NeurotlonProtocol.FootballElementLimitDefaultSeconds);
            }
        }

        // Порог долёта и докатывания (дартс, футбол). Не передано или не число: по умолчанию; вне границ: ближайшая граница.
        public float ReachForce
        {
            get
            {
                return Clamped(Rules.reach_force, NeurotlonProtocol.ReachForceMin, NeurotlonProtocol.ReachForceMax,
                    NeurotlonProtocol.ReachForceDefault);
            }
        }

        // Сколько окружность прицела держит размер после открытия глаз и за сколько затем расширяется (дартс).
        // Не передано или не число: по умолчанию; вне границ: ближайшая граница.
        public float CircleHoldSeconds
        {
            get
            {
                return Clamped(Rules.circle_hold_s, NeurotlonProtocol.CircleHoldMin, NeurotlonProtocol.CircleHoldMax,
                    NeurotlonProtocol.CircleHoldDefault);
            }
        }

        public float CircleExpandSeconds
        {
            get
            {
                return Clamped(Rules.circle_expand_s, NeurotlonProtocol.CircleExpandMin, NeurotlonProtocol.CircleExpandMax,
                    NeurotlonProtocol.CircleExpandDefault);
            }
        }

        LaunchRules Rules { get { return Data.rules ?? new LaunchRules(); } }

        static int InRange(int value, int min, int max, int fallback)
        {
            return value >= min && value <= max ? value : fallback;
        }

        static float Clamped(float value, float min, float max, float fallback)
        {
            return float.IsNaN(value) ? fallback : Math.Max(min, Math.Min(max, value));
        }

        static int Odd(int value, int min, int max, int fallback)
        {
            return value % 2 == 1 ? InRange(value, min, max, fallback) : fallback;
        }

        // Участник стороны (понг): "left" или "right".
        public LaunchParticipant BySide(string side)
        {
            foreach (var p in Data.participants)
            {
                if (p.side == side) return p;
            }
            throw new NeurotlonLaunchException("нет участника со стороной " + side);
        }

        // Сигнал игрока в понге: emg_left или emg_right.
        public string SignalOf(LaunchParticipant participant)
        {
            if (string.IsNullOrEmpty(participant.side))
            {
                throw new NeurotlonLaunchException("у " + participant.code + " нет стороны");
            }
            return "emg_" + participant.side;
        }

        // Значение после `--launch` (или `--launch=<путь>`) или null.
        public static string FindLaunchPath(string[] args)
        {
            for (int i = 0; i < args.Length; i++)
            {
                if (args[i] == "--launch" && i + 1 < args.Length) return args[i + 1];
                if (args[i].StartsWith("--launch=", StringComparison.Ordinal))
                {
                    return args[i].Substring("--launch=".Length);
                }
            }
            return null;
        }

        public static NeurotlonLaunch FromCommandLine()
        {
            return FromArgs(Environment.GetCommandLineArgs());
        }

        public static NeurotlonLaunch FromArgs(string[] args)
        {
            string path = FindLaunchPath(args);
            if (path == null) path = Environment.GetEnvironmentVariable(LaunchEnv); // для запуска из редактора
            if (path == null)
            {
                throw new NeurotlonLaunchException("не передан аргумент --launch <путь к launch.json>");
            }
            string json;
            try
            {
                json = File.ReadAllText(path);
            }
            catch (Exception e)
            {
                throw new NeurotlonLaunchException("launch.json не читается: " + e.Message);
            }
            return Parse(json);
        }

        public static NeurotlonLaunch Parse(string json)
        {
            LaunchFile data;
            try
            {
                data = JsonUtility.FromJson<LaunchFile>(json);
            }
            catch (Exception e)
            {
                throw new NeurotlonLaunchException("launch.json не разобран: " + e.Message);
            }
            if (data == null) throw new NeurotlonLaunchException("launch.json пустой");
            if (data.rules != null && ReachForceNotNumber.IsMatch(json)) data.rules.reach_force = float.NaN;
            if (data.rules != null && CircleHoldNotNumber.IsMatch(json)) data.rules.circle_hold_s = float.NaN;
            if (data.rules != null && CircleExpandNotNumber.IsMatch(json)) data.rules.circle_expand_s = float.NaN;
            Validate(data);
            return new NeurotlonLaunch { Data = data };
        }

        static void Validate(LaunchFile d)
        {
            if (d.protocol != NeurotlonProtocol.ProtocolVersion)
                throw new NeurotlonLaunchException("protocol должен быть 1");
            if (string.IsNullOrEmpty(d.session_id))
                throw new NeurotlonLaunchException("нет session_id");
            if (d.discipline != NeurotlonProtocol.DisciplineDarts
                && d.discipline != NeurotlonProtocol.DisciplineFootball
                && d.discipline != NeurotlonProtocol.DisciplinePong)
                throw new NeurotlonLaunchException("неизвестная дисциплина: " + d.discipline);
            if (d.duration_s < NeurotlonProtocol.DurationMinSeconds
                || d.duration_s > NeurotlonProtocol.DurationMaxSeconds)
                throw new NeurotlonLaunchException("duration_s вне диапазона 10..3600");
            if (d.max_points < 0 || d.max_points > NeurotlonProtocol.MaxPointsMax)
                throw new NeurotlonLaunchException("max_points вне диапазона 1..1000");
            if (d.bridge == null || string.IsNullOrEmpty(d.bridge.host) || d.bridge.port < 1
                || d.bridge.port > 65535)
                throw new NeurotlonLaunchException("bridge.host / bridge.port заданы неверно");
            if (string.IsNullOrEmpty(d.result_path))
                throw new NeurotlonLaunchException("нет result_path");
            ValidateSignals(d);
            ValidateParticipants(d);
        }

        // Допустимые наборы launch.signals (порядок не важен); пустой список JsonUtility означает «поля нет».
        static void ValidateSignals(LaunchFile d)
        {
            if (d.signals == null || d.signals.Length == 0) return;
            bool football = d.discipline == NeurotlonProtocol.DisciplineFootball;
            bool allowed = SameSet(d.signals, NeurotlonProtocol.SignalsFor(d.discipline))
                || (football && SameSet(d.signals, new[] { NeurotlonProtocol.SignalEmgLeft, NeurotlonProtocol.SignalEmgRight }))
                || (football && SameSet(d.signals, new[] { NeurotlonProtocol.SignalEmg }));
            if (!allowed)
                throw new NeurotlonLaunchException(d.discipline + ": недопустимый набор signals: " + string.Join(", ", d.signals));
        }

        // expected без повторов: равная длина и все элементы на месте значат тот же набор.
        static bool SameSet(string[] actual, string[] expected)
        {
            if (actual.Length != expected.Length) return false;
            foreach (var name in expected)
            {
                if (Array.IndexOf(actual, name) < 0) return false;
            }
            return true;
        }

        static void ValidateParticipants(LaunchFile d)
        {
            int expected = d.discipline == NeurotlonProtocol.DisciplinePong ? 2 : 1;
            if (d.participants == null || d.participants.Length != expected)
                throw new NeurotlonLaunchException(d.discipline + ": нужно участников: " + expected);
            foreach (var p in d.participants)
            {
                if (p.code == null || !CodePattern.IsMatch(p.code))
                    throw new NeurotlonLaunchException("неверный ID участника: " + p.code);
            }
            if (expected == 2)
            {
                string a = d.participants[0].side, b = d.participants[1].side;
                bool ok = (a == NeurotlonProtocol.SideLeft && b == NeurotlonProtocol.SideRight)
                    || (a == NeurotlonProtocol.SideRight && b == NeurotlonProtocol.SideLeft);
                if (!ok) throw new NeurotlonLaunchException("pong: нужны стороны left и right");
            }
        }
    }
}
