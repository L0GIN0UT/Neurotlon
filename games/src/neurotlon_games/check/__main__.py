"""`neurotlon-game-check --discipline pong -- <команда игры>`: проверка игры по контракту."""

from __future__ import annotations

import argparse
import io
import json
import math
import sys
from collections.abc import Sequence
from pathlib import Path

from neurotlon_bridge.scripted import CYCLE_S
from neurotlon_bridge.source import PROFILES

from .checks import (
    DEFAULT_SIGNALS,
    TUTORIAL_READ_S,
    UNCALIBRATED_WAIT_S,
    Options,
    launch_problem,
    run_check,
)

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_USAGE = 2

DEFAULT_DURATION_S = 10
FOOTBALL_MIN_DURATION_S = 60  # змейка идёт первой и занимает около 15 с, потом ворота
# дартс по умолчанию: полный круг сценария эмулятора, чтобы в зачётной части были импульсы (burst)
DARTS_DEFAULT_DURATION_S = int(CYCLE_S)

DESCRIPTION = """\
Запускает игру так же, как лаунчер стенда, с эмулированным мостом, который сам калибрует
сигналы до запуска игры (как лаунчер) и двигает их, и проверяет: запуск, подключение к мосту,
что игра сама не калибрует, выход вовремя, result.json (схема, session_id, правила сервера,
один победитель в понге). Вторым запуском проверяет игру без калибровки: она должна сразу
записать aborted (FAIL, если зависла). Код выхода 0 только если нет ни одного FAIL.
Команда игры задаётся после `--`, лаунчер допишет к ней `--launch <путь>`.
В `launch.json` проверка кладёт `signals` (по умолчанию: дартс eeg,emg; футбол и понг
emg_left,emg_right; запасной режим футбола: --signals emg) и, если заданы, `rules`.
Понг играется до конца матча (сеты), а не по duration_s: срок проверки duration_s + grace-s.

Примеры:
  neurotlon-game-check --discipline pong --rules sets=3 --rules points_to_win=3 -- Pong.exe
  neurotlon-game-check --discipline football --signals emg -- Football.exe
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="neurotlon-game-check",
        description=DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--discipline", required=True, choices=sorted(PROFILES))
    parser.add_argument(
        "--duration-s",
        type=int,
        default=None,
        help=f"duration_s в launch.json, от {DEFAULT_DURATION_S} (понг по умолчанию столько же, "
        f"дартс {DARTS_DEFAULT_DURATION_S}); футбол от и по умолчанию {FOOTBALL_MIN_DURATION_S}",
    )
    parser.add_argument(
        "--signals",
        type=parse_signals,
        default=None,
        metavar="A,B",
        help="signals в launch.json через запятую (по умолчанию: "
        + "; ".join(f"{d} {','.join(s)}" for d, s in DEFAULT_SIGNALS.items())
        + ")",
    )
    parser.add_argument(
        "--rules",
        type=parse_rule,
        action="append",
        default=[],
        metavar="КЛЮЧ=ЗНАЧЕНИЕ",
        help="настройка rules в launch.json, можно несколько раз (throws=10, goal_balls=3, "
        "points_to_win=3, sets=3, reach_force=0.35, circle_hold_s=1, circle_expand_s=3)",
    )
    parser.add_argument(
        "--trial-seconds",
        type=float,
        default=None,
        help="дописать к команде игры --trial-seconds N (Unity: тренировка после обучения, "
        "0 без неё). Без флага не дописывается: 60 с укладываются в grace-s",
    )
    parser.add_argument(
        "--max-points",
        type=int,
        default=None,
        help="max_points в launch.json: лимит очков за секцию дартса и футбола "
        "(по умолчанию по rules: дартс 2*throws, футбол 5+goal_balls)",
    )
    parser.add_argument(
        "--grace-s",
        type=float,
        default=420.0,
        help="запас на выход сверх duration_s, как у лаунчера (по умолчанию 420)",
    )
    parser.add_argument(
        "--bridge-speed",
        type=float,
        default=10.0,
        help="во сколько раз быстрее мост проводит калибровку (по умолчанию 10)",
    )
    parser.add_argument(
        "--tutorial-read-seconds",
        type=float,
        default=TUTORIAL_READ_S,
        help="дописывается к команде игры: через столько секунд карточка обучения Unity-игры "
        f"закрывается без Enter (по умолчанию {TUTORIAL_READ_S:g}; 0: не передавать)",
    )
    parser.add_argument(
        "--time-scale",
        type=float,
        default=1.0,
        help="ускорить таймеры игр на GameApp через NEUROTLON_TIME_SCALE (для тестов)",
    )
    parser.add_argument(
        "--abort-test",
        action="store_true",
        help="вместо обычной проверки оборвать мост: прервётся ли игра (необязательно)",
    )
    parser.add_argument(
        "--no-uncalibrated-test",
        action="store_true",
        help="не запускать игру второй раз без калибровки (по умолчанию запускается)",
    )
    parser.add_argument(
        "--uncalibrated-wait-s",
        type=float,
        default=UNCALIBRATED_WAIT_S,
        help=f"сколько ждать выхода игры без калибровки (по умолчанию {UNCALIBRATED_WAIT_S:g})",
    )
    parser.add_argument("--abort-wait-s", type=float, default=None, help="сколько ждать выхода")
    parser.add_argument(
        "--keep", type=Path, default=None, help="папка, куда сохранить файлы сессии"
    )
    return parser


def parse_signals(text: str) -> tuple[str, ...]:
    names = tuple(part.strip() for part in text.split(",") if part.strip())
    if not names:
        raise argparse.ArgumentTypeError("нужен хотя бы один сигнал")
    return names


def parse_rule(text: str) -> tuple[str, int | float | bool]:
    name, sep, value = text.partition("=")
    if sep and name:
        if value in ("true", "false"):
            return name, value == "true"
        for number in (int, float):
            try:
                parsed = number(value)
            except ValueError:
                continue
            if math.isfinite(parsed):  # NaN и бесконечность в JSON не пишутся
                return name, parsed
    raise argparse.ArgumentTypeError(f"ожидается ключ=число|true|false, а не {text!r}")


def split_command(argv: Sequence[str]) -> tuple[list[str], list[str]]:
    """Аргументы проверки и команда игры (всё после первого `--`)."""
    args = list(argv)
    if "--" not in args:
        return args, []
    index = args.index("--")
    return args[:index], args[index + 1 :]


def main(argv: Sequence[str] | None = None) -> int:
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="replace")  # консоль не в UTF-8 не должна ронять отчёт
    own, command = split_command(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(own)
    if not command:
        parser.error("после `--` нужна команда запуска игры")
    minimum = FOOTBALL_MIN_DURATION_S if args.discipline == "football" else DEFAULT_DURATION_S
    default = DARTS_DEFAULT_DURATION_S if args.discipline == "darts" else minimum
    duration_s: int = default if args.duration_s is None else args.duration_s
    if duration_s < minimum:
        parser.error(f"duration-s для {args.discipline} не меньше {minimum}")
    if args.time_scale <= 0 or args.bridge_speed <= 0:
        parser.error("time-scale и bridge-speed больше 0")
    if args.trial_seconds is not None and args.trial_seconds < 0:
        parser.error("trial-seconds не меньше 0")
    if args.tutorial_read_seconds < 0:
        parser.error("tutorial-read-seconds не меньше 0")
    if args.uncalibrated_wait_s <= 0:
        parser.error("uncalibrated-wait-s больше 0")
    if args.max_points is not None and not 1 <= args.max_points <= 1000:
        parser.error("max-points от 1 до 1000")
    options = Options(
        discipline=args.discipline,
        command=tuple(command),
        duration_s=duration_s,
        max_points=args.max_points,
        grace_s=args.grace_s,
        bridge_speed=args.bridge_speed,
        time_scale=args.time_scale,
        abort_test=args.abort_test,
        abort_wait_s=args.abort_wait_s,
        keep_dir=args.keep,
        uncalibrated_test=not args.no_uncalibrated_test,
        uncalibrated_wait_s=args.uncalibrated_wait_s,
        signals=args.signals,
        rules=dict(args.rules),
        trial_seconds=args.trial_seconds,
        tutorial_read_s=args.tutorial_read_seconds,
    )
    problem = launch_problem(options)
    if problem:
        parser.error(problem)
    limit = {} if options.section_limit is None else {"max_points": options.section_limit}
    extra = json.dumps({**options.launch_extra, **limit}, ensure_ascii=False)
    print(f"Проверка игры: {args.discipline}, duration_s={duration_s}, {extra}", flush=True)
    report = run_check(options)
    print(report.format())
    return EXIT_PASS if report.passed else EXIT_FAIL


if __name__ == "__main__":
    sys.exit(main())
