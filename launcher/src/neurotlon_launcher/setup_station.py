"""Режим настройки для веб-интерфейса: форма, проверка подключения, датчики, сохранение.

Работает вместо обычной станции, пока настроек нет (или админ вызвал настройку сам).
Снимок состояния — `kind: "setup"`; команды:
- `setup_check`, `setup_save` с полями формы;
- `setup_form` с полями формы: окно шлёт её при вводе токена и адреса, ядро через 0,7 с само
  узнаёт дисциплину станции (роли датчиков); при открытии с сохранённым токеном то же;
- `sensors_scan_start`, `sensors_scan_stop` — фоновый поиск датчиков (`SensorSession`);
- `sensors_assign` `{role, id}`, `sensors_unassign` `{role}` — назначение датчика роли;
- `sensors_scan` — прежний блокирующий поиск (останется до обновления окна).

Назначение датчиков ведёт ядро: окно присылает только команды, а в проверку и сохранение
берётся то, что назначено сейчас.
"""

from __future__ import annotations

import dataclasses
import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import texts
from .config import ConfigError
from .disciplines import DEFAULT_CIRCLE_EXPAND_S, DEFAULT_CIRCLE_HOLD_S, DEFAULT_REACH_FORCE
from .game import bridge_listening
from .neuroplay import DEFAULT_EXE, NEUROPLAY_OPEN, NeuroPlayControl, NeuroPlayFactory
from .sensor_session import MAX_ID, SensorSession
from .sensors import SCAN_SECONDS, SensorDevice, roles_for
from .setup import OFFLINE, CheckResult, SetupForm, SetupService
from .sound import DEFAULT_SOUND_ENABLED, DEFAULT_SOUND_TICKS, DEFAULT_SOUND_VOLUME
from .web_bridge import CommandRejected, LiveState

log = logging.getLogger(__name__)

SETUP_ACTIONS = frozenset({"setup_check", "setup_save", "sensors_scan", "setup_form"})
PROBE_RETRY_S = 5.0  # повтор пробы после сетевой ошибки
AUTO_CHECK_DELAY_S = 0.7  # пауза после ввода токена: проверка не бежит на каждую букву
SENSOR_ACTIONS = frozenset(
    {"sensors_scan_start", "sensors_scan_stop", "sensors_assign", "sensors_unassign"}
)
TICK_S = 0.25  # как часто снимок обновляется из потока поиска: не чаще четырёх раз в секунду
MAX_ROLE = 32


def form_from(value: Any) -> SetupForm | None:
    """Поля формы из JSON; `None`, если пришло что-то другое.

    Назначение датчиков (`devices`) из окна не берётся: его ведёт ядро.
    """
    if not isinstance(value, dict):
        return None
    fields: dict[str, Any] = {}
    for key in (
        "server_url",
        "token",
        "game_path",
        "ca_file",
        "camera",
        "sensors",
        "neuroplay_path",
    ):
        item = value.get(key, "")
        if not isinstance(item, str) or len(item) > 4096:
            return None
        fields[key] = item
    single = value.get("single_sensor", False)
    record = value.get("record_signals", False)
    if not isinstance(single, bool) or not isinstance(record, bool):
        return None
    fields["single_sensor"], fields["record_signals"] = single, record
    reach = value.get("reach_force", DEFAULT_REACH_FORCE)
    if not isinstance(reach, int | float) or isinstance(reach, bool):
        return None
    fields["reach_force"] = float(reach)  # границы проверяет `SetupService`
    sound_on = value.get("calibration_sound", DEFAULT_SOUND_ENABLED)
    ticks = value.get("sound_ticks", DEFAULT_SOUND_TICKS)
    volume = value.get("sound_volume", DEFAULT_SOUND_VOLUME)
    if not isinstance(sound_on, bool) or not isinstance(ticks, bool):
        return None
    if not isinstance(volume, int) or isinstance(volume, bool):
        return None
    fields["calibration_sound"], fields["sound_ticks"], fields["sound_volume"] = (
        sound_on,
        ticks,
        volume,
    )
    for key, default in (
        ("circle_hold_s", DEFAULT_CIRCLE_HOLD_S),
        ("circle_expand_s", DEFAULT_CIRCLE_EXPAND_S),
    ):
        number = value.get(key, default)
        if not isinstance(number, int | float) or isinstance(number, bool):
            return None
        fields[key] = float(number)  # границы проверяет `SetupService`
    return SetupForm(**fields)


def _probe_key(form: SetupForm) -> tuple[str, str, str]:
    return form.server_url.strip().rstrip("/"), form.token.strip(), form.ca_file.strip()


def _same_fields(a: SetupForm, b: SetupForm) -> bool:
    """Формы совпадают без учёта назначения датчиков (его сверяют по версии)."""
    return dataclasses.replace(a, devices={}) == dataclasses.replace(b, devices={})


def _sensor_args(action: str, value: Any) -> tuple[str, str] | None:
    """Проверенные `(role, id)` команды назначения; `None` — аргументы не годятся."""
    if not isinstance(value, dict):
        return None
    role = value.get("role")
    if not isinstance(role, str) or not 0 < len(role) <= MAX_ROLE:
        return None
    if action == "sensors_unassign":
        return role, ""
    device_id = value.get("id")
    if not isinstance(device_id, str) or not 0 < len(device_id) <= MAX_ID:
        return None
    return role, device_id


class SetupStation(LiveState):
    def __init__(
        self,
        service: SetupService,
        error: str | None = None,
        *,
        session: SensorSession | None = None,
        clock: Callable[[], float] = time.monotonic,
        neuroplay: NeuroPlayFactory | None = None,
    ) -> None:
        super().__init__()
        self._neuroplay_factory = neuroplay
        self._neuroplay: NeuroPlayControl | None = None
        self._service = service
        self._clock = clock
        self._lock = threading.Lock()
        self._phase = "form"  # form → checking → ok → saved
        self._error = error
        self._discipline: str | None = None
        self._game = ""
        self._checked: SetupForm | None = None
        self._checked_version = -1
        self._scan_phase = "idle"  # прежний поиск: idle → scanning → done
        self._scan_devices: list[SensorDevice] = []
        self._scan_error: str | None = None
        self._probe_form: SetupForm | None = None  # форма, по которой роли ждут проверки
        self._probe_key: tuple[str, str, str] | None = None  # адрес, токен, сертификат
        self._probe_due: float | None = None
        self._probing = False
        self._probe_retried = False  # после сетевой ошибки одна повторная проба
        self._probe_error = False  # `error` пришла из автопроверки: при правке формы уходит
        self._defaults = service.defaults()
        self._recordings_dir = service.recordings_dir()
        # что выбрано в окне: от этого зависит, нужна ли программа повязки
        self._program_path = str(self._defaults["neuroplay_path"])
        self._mode = str(self._defaults["sensors"])
        self._single = bool(self._defaults["single_sensor"])  # режим одного датчика из формы
        saved_devices = service.sensors.saved_devices()
        self._old_football_roles = bool({"eeg", "emg"} & set(saved_devices))
        self._session = session or self._make_session()
        self._session.load_assigned(saved_devices)
        self._frozen_sensors: dict[str, Any] | None = None  # список на момент сохранения
        self._ticker: threading.Thread | None = None
        self.saved = threading.Event()
        self._publish()

    def _make_session(self) -> SensorSession:
        host, port = self._service.bridge_endpoint()
        return SensorSession(
            self._service.sensors.discovery_factory(),
            bridge_busy=lambda: bridge_listening(host, port),
        )

    def _roles(self) -> tuple[str, ...]:
        """Роли датчиков с учётом режима одного датчика. Под замком."""
        return roles_for(self._discipline, self._single)

    def _show_roles(self) -> None:
        """Дисциплина известна: на экране роли её режима. Назначения других ролей хранятся
        до сохранения."""
        if self._discipline is not None:
            self._session.show_roles(self._roles())

    def _roles_hint(self) -> str | None:
        """Подсказка тому, у кого в `bridge.toml` остались прежние роли футбола с ЭЭГ."""
        roles = self._roles()
        if self._discipline != "football" or not self._old_football_roles or len(roles) != 2:
            return None
        return None if set(roles) <= set(self._session.assigned()) else texts.FOOTBALL_OLD_ROLES

    def _publish(self) -> None:
        defaults = self._defaults
        self.publish(
            {
                "discipline": "",
                "players_needed": 1,
                "status": {"pending": 0, "rejected": 0, "online": None},
                "state": {
                    "kind": "setup",
                    "phase": self._phase,
                    "error": self._error,
                    "discipline": self._discipline,
                    "players_needed": (2 if self._discipline == "pong" else 1)
                    if self._discipline
                    else None,
                    "form": {
                        k: defaults[k]
                        for k in (
                            "server_url",
                            "game_path",
                            "ca_file",
                            "camera",
                            "sensors",
                            "devices",
                            "circle_hold_s",
                            "circle_expand_s",
                            "neuroplay_path",
                            "single_sensor",
                            "record_signals",
                            "reach_force",
                            "calibration_sound",
                            "sound_volume",
                            "sound_ticks",
                        )
                    },
                    "has_token": defaults["has_token"],
                    "games_bundled": defaults["games_bundled"],
                    "recordings_dir": self._recordings_dir,
                    "game": self._game,
                    "sensors_available": self._service.sensors.available,
                    "roles": list(self._roles()),
                    "roles_hint": self._roles_hint(),
                    "roles_known": self._discipline is not None,
                    "sensors": self._rate_contact(self._frozen_sensors or self._session.view()),
                    "neuroplay": self._neuroplay.view() if self._neuroplay else None,
                    "scan": {
                        "seconds": SCAN_SECONDS,
                        "phase": self._scan_phase,
                        "devices": [d.view() for d in self._scan_devices],
                        "error": self._scan_error,
                    },
                },
            }
        )

    def _rate_contact(self, sensors: dict[str, Any]) -> dict[str, Any]:
        """Посадка повязки в строке ЭЭГ: по оценке NeuroPlayPro, если она про этот поток."""
        control = self._neuroplay
        if control is None:
            return sensors
        rows = [
            {
                **row,
                "electrodes": control.contact.rate(
                    row["electrodes"],
                    stream=f"{row['name']} {row['serial']} {row['address']}",
                    host=str(row.get("host") or ""),
                ),
            }
            if row["role"] == "eeg" and row["electrodes"]
            else row
            for row in sensors["devices"]
        ]
        return {**sensors, "devices": rows}

    # --- жизнь ----------------------------------------------------------------------------

    def start(self) -> None:
        """Поиск стартует сам при входе в настройку в режиме «настоящие датчики»."""
        if self._service.sensors.available and self._defaults["sensors"] == "hardware":
            self._session.scan_start()
        saved = self._defaults
        if saved["has_token"] and saved["server_url"]:
            with self._lock:  # открыли с сохранённым токеном: роли узнаются сами
                self._plan_probe(
                    SetupForm(
                        server_url=saved["server_url"],
                        ca_file=saved["ca_file"],
                        single_sensor=self._single,
                    )
                )
        self._ticker = threading.Thread(target=self._run, name="setup-ticker", daemon=True)
        self._ticker.start()

    def stop(self) -> None:
        super().stop()
        if self._ticker is not None:
            self._ticker.join(timeout=2)
        self._session.close()  # датчики отпускаются при выходе без сохранения
        self._drop_neuroplay()

    def _run(self) -> None:
        while not self._stop.wait(TICK_S):
            try:
                self.tick()
            except Exception:
                log.exception("setup tick failed")

    def tick(self) -> None:
        """Шаг фоновой работы: поиск датчиков, автопроверка токена, свежий снимок."""
        self._session.tick()
        self._follow_neuroplay()
        form: SetupForm | None = None
        with self._lock:
            due = self._probe_due
            if (
                due is not None
                and self._clock() >= due
                and not self._probing
                and self._phase not in {"checking", "saved"}
            ):
                form, self._probe_due, self._probing = self._probe_form, None, True
            self._publish()
        if form is not None:
            threading.Thread(
                target=self._probe, args=(form,), name="setup-probe", daemon=True
            ).start()

    def _follow_neuroplay(self) -> None:
        """Станция дартса с настоящими датчиками: NeuroPlayPro запускается уже на настройке."""
        factory = self._neuroplay_factory
        if factory is None:
            return
        with self._lock:
            wanted = self._discipline == "darts" and self._mode == "hardware"
            path = Path(self._program_path)
        if not wanted:
            self._drop_neuroplay()
        elif self._neuroplay is None or self._neuroplay.exe != path:
            self._drop_neuroplay()
            control = factory(path)
            control.start()
            self._neuroplay = control

    def _drop_neuroplay(self) -> None:
        control, self._neuroplay = self._neuroplay, None
        if control is not None:
            control.stop()  # программа остаётся работать

    def _remember_program(self, form: SetupForm) -> None:
        """Под замком."""
        self._mode = form.sensors
        self._program_path = form.neuroplay_path.strip().strip('"') or DEFAULT_EXE

    # --- команды --------------------------------------------------------------------------

    def command(self, action: str, value: Any) -> bool:
        if action in SENSOR_ACTIONS:
            return self._sensor_command(action, value)
        if action == NEUROPLAY_OPEN:
            control = self._neuroplay
            if control is None:
                return False
            control.open()
            return True
        if action not in SETUP_ACTIONS:
            return False
        if action == "sensors_scan":
            return self._start_scan()
        form = form_from(value)
        if form is None:
            return False
        if action == "setup_form":
            with self._lock:
                if self._phase in {"checking", "saved"}:
                    return True  # поздняя форма из окна: тихо игнорируем
                self._remember_program(form)
                if form.single_sensor != self._single and self._phase == "ok":
                    self._phase, self._checked = "form", None
                self._plan_probe(form)
                self._publish()
            return True
        with self._lock:
            if self._phase in {"checking", "saved"}:
                return False
            self._single = form.single_sensor
            self._remember_program(form)
            self._show_roles()
            version = self._session.version  # раньше назначения: гонка даст лишнюю проверку
            form = dataclasses.replace(form, devices=self._session.all_assigned())
            if action == "setup_check":
                self._phase, self._error, self._discipline = "checking", None, None
                self._game = ""
                self._probe_key, self._probe_due = _probe_key(form), None
                self._probe_form = None  # ответ прежней пробы не затрёт полную проверку
                self._probe_error = False
                threading.Thread(
                    target=self._check, args=(form, version), name="setup-check", daemon=True
                ).start()
                self._publish()
                return True
            just_saved = self._save(form)
            self._publish()
        if just_saved:
            try:
                self._session.close()  # без замка станции: датчики отпускаются до 10 с
            except Exception:
                log.exception("поиск датчиков не закрылся, всё равно перезапускаем")
            finally:
                self.saved.set()  # настройки записаны: стенд должен перезапуститься
        return True

    def _plan_probe(self, form: SetupForm) -> None:
        """Токен или адрес сменились: роли неизвестны, проверка через паузу. Под замком."""
        self._single = form.single_sensor
        self._show_roles()
        key = _probe_key(form)
        if key == self._probe_key:
            return  # то же самое уже проверено или проверяется
        self._probe_key = key
        self._discipline, self._game, self._probe_due = None, "", None
        if self._probe_error:
            self._error, self._probe_error = None, False
        if self._phase == "ok":
            self._phase, self._checked = "form", None
        ready = self._service.probe_ready(form)
        self._probe_form = form if ready else None
        self._probe_retried = False
        if ready:
            self._probe_due = self._clock() + AUTO_CHECK_DELAY_S

    def _probe(self, form: SetupForm) -> None:
        try:
            result = self._service.probe(form)
        except Exception:
            log.exception("setup probe failed")
            result = CheckResult(None, texts.SETUP_FAILED)
        with self._lock:
            self._probing = False
            if self._probe_form is not form or self._phase in {"checking", "saved"}:
                return  # форму успели поменять или запустили полную проверку: результат устарел
            if result.error == OFFLINE and not self._probe_retried:
                self._probe_retried = True
                self._probe_due = self._clock() + PROBE_RETRY_S  # сеть могла моргнуть
                return
            self._discipline = result.discipline
            self._show_roles()
            self._error, self._probe_error = result.error, result.error is not None
            self._publish()

    def _sensor_command(self, action: str, value: Any) -> bool:
        with self._lock:
            allowed = self._roles()
            if self._phase == "saved":
                return False  # датчики уже отпущены для рабочего моста
            if self._discipline is None and action == "sensors_assign":
                raise CommandRejected(texts.ENTER_TOKEN)
        if not self._service.sensors.available:
            return False
        if action == "sensors_scan_start":
            ok = self._session.scan_start()
        elif action == "sensors_scan_stop":
            ok = self._session.scan_stop()
        else:
            args = _sensor_args(action, value)
            unknown_roles = self._discipline is None and action == "sensors_unassign"
            if args is None or (args[0] not in allowed and not unknown_roles):
                return False
            before = self._session.version
            if action == "sensors_assign":
                ok = self._session.assign(*args)
            else:
                ok = self._session.unassign(args[0])
            if ok and self._session.version != before:
                self._assignment_changed()
        with self._lock:
            self._publish()
        return ok

    def _assignment_changed(self) -> None:
        """Проверенное устарело: перед сохранением нужна новая проверка."""
        with self._lock:
            if self._phase == "ok":
                self._phase, self._checked = "form", None

    def _start_scan(self) -> bool:
        with self._lock:
            if self._scan_phase == "scanning" or not self._service.sensors.available:
                return False
            self._scan_phase, self._scan_error = "scanning", None
        self._session.scan_stop()  # два поиска разом Bluetooth не любит
        with self._lock:
            threading.Thread(target=self._scan, name="sensors-scan").start()
            self._publish()
        return True

    def _scan(self) -> None:
        try:
            devices, error = self._service.sensors.scan()
        except Exception:
            log.exception("sensor scan failed")
            devices, error = [], texts.SETUP_FAILED
        with self._lock:
            self._scan_devices, self._scan_error, self._scan_phase = devices, error, "done"
            self._publish()

    def _check(self, form: SetupForm, version: int) -> None:
        try:
            if form.sensors != "hardware":
                # Режим сменили на эмулятор: Bluetooth не держим. Отключение датчиков занимает
                # секунды, поэтому оно здесь, а не под замком станции.
                self._session.halt()
            result = self._service.check(form)
        except Exception:
            log.exception("setup check failed")
            result = CheckResult(None, texts.SETUP_FAILED)
        with self._lock:
            self._discipline, self._game = result.discipline, result.game
            self._show_roles()
            changed = self._session.version != version  # назначение менялось, пока проверяли
            ok = result.ok and not changed
            self._phase = "ok" if ok else "form"
            self._error = result.error
            self._checked = form if ok else None
            self._checked_version = version
            self._publish()

    def _save(self, form: SetupForm) -> bool:
        """Сохранить можно только то, что только что прошло проверку, с тем же назначением."""
        if (
            self._phase != "ok"
            or self._checked is None
            or not _same_fields(form, self._checked)
            or self._session.version != self._checked_version
        ):
            self._error = texts.SETUP_CHECK_FIRST
            return False
        try:
            self._service.save(form, self._discipline)
        except (ConfigError, OSError) as exc:
            self._error = str(exc)
            return False
        self._phase, self._error = "saved", None
        self._frozen_sensors = self._session.view()  # закрытие поиска сбросит связи и фазу
        self._defaults = self._service.defaults()
        return True
