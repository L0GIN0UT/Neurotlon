import logging
from pathlib import Path

import pytest

from neurotlon_launcher.__main__ import EXIT_CONFIG, build_parser, main


def test_launch_token_is_required(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--config", str(tmp_path / "launcher.toml")]) == EXIT_CONFIG
    assert "--ui-token" in capsys.readouterr().err


def test_parser_flags() -> None:
    args = build_parser().parse_args(
        ["--config", "x.toml", "--ui-token", "t" * 16, "--ui-port", "9000", "--setup"]
    )
    assert (args.config, args.ui_token, args.ui_port, args.setup) == (
        Path("x.toml"),
        "t" * 16,
        9000,
        True,
    )
    defaults = build_parser().parse_args([])
    assert (defaults.config, defaults.ui_port, defaults.setup) == (Path("launcher.toml"), 0, False)


@pytest.mark.parametrize("setup", [False, True])
def test_the_replaced_eeg_method_is_written_to_the_log_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, setup: bool
) -> None:
    (tmp_path / "station.token").write_text("a-very-long-station-token", encoding="utf-8")
    config = tmp_path / "launcher.toml"
    config.write_text(
        'server_url = "https://h"\ntoken_file = "station.token"\n'
        '[game]\ncommand = ["g.exe"]\n[bridge]\neeg_method = "emotions"\n',
        encoding="utf-8",
    )
    from neurotlon_launcher import __main__ as entry

    monkeypatch.setattr(entry, "run_web", lambda *args, **kwargs: None)
    monkeypatch.setattr(entry, "serve_bridge", lambda *args, **kwargs: False)
    root = logging.getLogger()
    level = root.level
    monkeypatch.setattr(root, "handlers", [])  # как в настоящем процессе: журнал ещё не настроен
    try:
        args = ["--config", str(config), "--ui-token", "t" * 20]
        assert entry.main([*args, "--setup"] if setup else args) == 0
    finally:
        for handler in root.handlers:
            handler.close()
        root.setLevel(level)
    written = (tmp_path / "data" / "launcher.log").read_text(encoding="utf-8")
    assert 'eeg_method = "emotions" не используется' in written
