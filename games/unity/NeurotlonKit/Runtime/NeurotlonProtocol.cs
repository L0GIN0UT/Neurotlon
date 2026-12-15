// Константы контрактов shared/game-launch.* и shared/bridge-protocol.*.
// Значения проверяет тест games/tests/test_unity_kit.py: менять только вместе со схемами.
namespace Neurotlon
{
    public static class NeurotlonProtocol
    {
        public const int ProtocolVersion = 1;

        // Сигналы моста (SignalName)
        public const string SignalEeg = "eeg";
        public const string SignalEmg = "emg";
        public const string SignalEmgLeft = "emg_left";
        public const string SignalEmgRight = "emg_right";

        // Шаги калибровки (CalibrationStep)
        public const string StepRest = "rest";
        public const string StepContract = "contract";
        public const string StepCycle = "cycle";
        public const string StepBlocks = "blocks"; // только eeg, мост объявляет eeg_blocks

        // Фазы шага cycle (Phase)
        public const string PhaseTense = "tense";
        public const string PhaseRelax = "relax";

        // Возможности моста (Feature, hello.features)
        public const string FeatureBurst = "burst";
        public const string FeatureEmgCycle = "emg_cycle";
        public const string FeatureCalibrationState = "calibration_state";
        public const string FeatureStrike = "strike";
        public const string FeatureEegBlocks = "eeg_blocks";
        public const string FeatureEyesClosed = "eyes_closed"; // sample.signals.eeg.eyes_closed

        // Состояние датчика (SensorState)
        public const string SensorStateConnecting = "connecting";
        public const string SensorStateConnected = "connected";
        public const string SensorStateDisconnected = "disconnected";
        public const string SensorStateEmulated = "emulated";

        // Качество потока датчика (LinkQuality, sensor.quality); нет поля значит ok
        public const string LinkQualityOk = "ok";
        public const string LinkQualityPoor = "poor";
        public const string LinkQualityBad = "bad";
        public const string LinkQualityFlat = "flat";
        public const string LinkQualityRail = "rail";
        public const string LinkQualityRecovering = "recovering";

        // Почему значение нельзя использовать (InvalidReason)
        public const string InvalidArtifact = "artifact";
        public const string InvalidNoContact = "no_contact";
        public const string InvalidDisconnected = "disconnected";
        public const string InvalidStale = "stale";
        public const string InvalidNotCalibrated = "not_calibrated";

        // Ход калибровки (Calibration.status)
        public const string CalibStatusRunning = "running";
        public const string CalibStatusDone = "done";
        public const string CalibStatusFailed = "failed";

        // Дисциплины (Discipline)
        public const string DisciplineDarts = "darts";
        public const string DisciplineFootball = "football";
        public const string DisciplinePong = "pong";

        // Стороны в понге (Participant.side)
        public const string SideLeft = "left";
        public const string SideRight = "right";

        // Результат (Result.status, Entry.outcome, Entry.reason)
        public const string ResultStatusFinished = "finished";
        public const string ResultStatusAborted = "aborted";
        public const string OutcomeCompleted = "completed";
        public const string OutcomeNotCompleted = "not_completed";
        public const string NotDoneParticipantRefused = "participant_refused";
        public const string NotDoneHealth = "health";
        public const string NotDoneEquipment = "equipment";
        public const string NotDoneNoShow = "no_show";
        public const string NotDoneOther = "other";

        // Типы сообщений
        public const string MessageHello = "hello";
        public const string MessageSample = "sample";
        public const string MessageSensor = "sensor";
        public const string MessageCalibration = "calibration";
        public const string MessageBurst = "burst";
        public const string MessageStrike = "strike";
        public const string MessageCalibrate = "calibrate";
        public const string MessageReset = "reset";
        public const string MessageElectrodes = "electrodes"; // посадка электродов для лаунчера: игра пропускает

        // Лимиты схемы Result
        public const int ResultReasonMaxLength = 200;
        public const int ResultPointsMax = 1000;
        public const int SnakePointsMax = 5;
        public const int GoalPointsMax = 10;
        public const int SetsMax = 9;
        public const int SetScoreLength = 2;
        public const int SetScoreMax = 99;
        public const int MaxPointsMax = 1000;
        public const int DurationMinSeconds = 10;
        public const int DurationMaxSeconds = 3600;

        // Настройки правил launch.rules: значения по умолчанию и границы (PongRules, DartsRules, FootballRules)
        public const int PongPointsToWinMin = 3;
        public const int PongPointsToWinMax = 21;
        public const int PongPointsToWinDefault = 5;
        public const int PongSetsMin = 1;
        public const int PongSetsMax = 9;
        public const int PongSetsDefault = 1;
        public const int DartsThrowsMin = 1;
        public const int DartsThrowsMax = 10;
        public const int DartsThrowsDefault = 3;
        public const int FootballGoalBallsMin = 1;
        public const int FootballGoalBallsMax = 10;
        public const int FootballGoalBallsDefault = 3;
        public const int FootballElementLimitMinSeconds = 30;
        public const int FootballElementLimitMaxSeconds = 300;
        public const int FootballElementLimitDefaultSeconds = 90;
        // reach_force (дартс, футбол): с этой силы рывка дротик долетает, а удар докатывается
        public const float ReachForceMin = 0.35f;
        public const float ReachForceMax = 0.9f;
        public const float ReachForceDefault = 0.6f;
        // circle_hold_s (дартс): сколько секунд после открытия глаз окружность прицела держит размер
        public const float CircleHoldMin = 0f;
        public const float CircleHoldMax = 5f;
        public const float CircleHoldDefault = 1f;
        // circle_expand_s (дартс): за сколько секунд затем окружность расширяется до исходной
        public const float CircleExpandMin = 1f;
        public const float CircleExpandMax = 10f;
        public const float CircleExpandDefault = 3f;

        // Набор дисциплины по умолчанию (launch.signals не передан). Чем игра пользуется на деле: NeurotlonLaunch.Signals.
        public static string[] SignalsFor(string discipline)
        {
            if (discipline == DisciplinePong)
            {
                return new[] { SignalEmgLeft, SignalEmgRight };
            }
            return new[] { SignalEeg, SignalEmg };
        }
    }
}
