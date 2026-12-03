"""Отладочная запись сигналов на диск (`--record-dir`), по умолчанию выключена."""

from .recorder import FileRecorder, SignalRecorder

__all__ = ["FileRecorder", "SignalRecorder"]
