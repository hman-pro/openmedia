"""Feature 011 T003: delivery mode, credential files and local settings (contracts/local-runtime.md)."""

from __future__ import annotations

from pathlib import Path

import pytest

from openmedia.config import ConfigError, DeliveryMode, Settings, TelegramApiCredential

TOKEN = "123456789:AA-this-value-must-never-be-rendered"
API_ID = "1234567"
API_HASH = "0123456789abcdef0123456789abcdef"
CAP = 536_870_912


def environment(api_dir: Path, **overrides: str) -> dict[str, str]:
    values = {"TELEGRAM_BOT_TOKEN": TOKEN, "OPENMEDIA_TELEGRAM_API_DIR": str(api_dir)}
    values.update(overrides)
    return values


def write_credentials(directory: Path, api_id: str | bytes | None = API_ID, api_hash: str | bytes | None = API_HASH) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for name, value in (("api_id", api_id), ("api_hash", api_hash)):
        if value is not None:
            (directory / name).write_bytes(value if isinstance(value, bytes) else value.encode())


def test_no_directory_or_empty_directory_is_hosted(tmp_path: Path) -> None:
    for api_dir in (tmp_path / "absent", tmp_path):
        settings = Settings.from_env(environment(api_dir))
        assert settings.delivery_mode is DeliveryMode.HOSTED
        assert settings.telegram_api is None
        assert settings.max_file_bytes == 50_000_000
        assert settings.work_dir == Path("/tmp/openmedia")
        assert settings.workspace_bytes == 128 * 1024 * 1024
        assert settings.health_path == Path("/tmp/openmedia/.openmedia-health.json")


def test_default_credential_directory() -> None:
    assert Settings.from_env({"TELEGRAM_BOT_TOKEN": TOKEN}).telegram_api_dir == Path("/run/openmedia/telegram-api")


def test_both_files_select_local_mode_with_defaults(tmp_path: Path) -> None:
    write_credentials(tmp_path)
    settings = Settings.from_env(environment(tmp_path))
    assert settings.delivery_mode is DeliveryMode.LOCAL
    assert settings.telegram_api == TelegramApiCredential(api_id=API_ID, api_hash=API_HASH)
    assert settings.max_file_bytes == CAP
    assert settings.workspace_bytes == 2 * CAP * 2
    assert settings.work_dir == Path("/var/lib/openmedia/work")
    # Health stays on the hosted work dir (tmpfs) in both modes.
    assert settings.health_path == Path("/tmp/openmedia/.openmedia-health.json")
    assert settings.hosted_work_dir == Path("/tmp/openmedia")


def test_health_path_follows_hosted_work_dir_in_local_mode(tmp_path: Path) -> None:
    write_credentials(tmp_path / "api")
    settings = Settings.from_env(environment(tmp_path / "api", OPENMEDIA_WORK_DIR="/run/om"))
    assert settings.health_path == Path("/run/om/.openmedia-health.json")


def test_local_workspace_default_scales_with_workers_and_cap(tmp_path: Path) -> None:
    write_credentials(tmp_path)
    settings = Settings.from_env(environment(
        tmp_path, OPENMEDIA_MAX_WORKERS="3", OPENMEDIA_LOCAL_MAX_FILE_BYTES="1000000"))
    assert settings.max_file_bytes == 1_000_000
    assert settings.workspace_bytes == 2 * 1_000_000 * 3


def test_local_settings_are_read(tmp_path: Path) -> None:
    write_credentials(tmp_path)
    settings = Settings.from_env(environment(
        tmp_path,
        OPENMEDIA_LOCAL_MAX_FILE_BYTES="100000000",
        OPENMEDIA_LOCAL_WORKSPACE_BYTES="300000000",
        OPENMEDIA_LOCAL_WORK_DIR="/data/work",
    ))
    assert (settings.max_file_bytes, settings.workspace_bytes, settings.work_dir) == (
        100_000_000, 300_000_000, Path("/data/work"))


def test_local_only_variables_are_ignored_in_hosted_mode(tmp_path: Path) -> None:
    settings = Settings.from_env(environment(
        tmp_path, OPENMEDIA_LOCAL_MAX_FILE_BYTES="garbage", OPENMEDIA_LOCAL_WORK_DIR="relative"))
    assert settings.delivery_mode is DeliveryMode.HOSTED
    assert settings.max_file_bytes == 50_000_000


@pytest.mark.parametrize(("name", "value", "text"), [
    ("OPENMEDIA_LOCAL_MAX_FILE_BYTES", "536870913", "OPENMEDIA_LOCAL_MAX_FILE_BYTES cannot exceed 536870912"),
    ("OPENMEDIA_LOCAL_MAX_FILE_BYTES", "0", "OPENMEDIA_LOCAL_MAX_FILE_BYTES must be a positive integer"),
    ("OPENMEDIA_LOCAL_WORKSPACE_BYTES", "1073741823", "OPENMEDIA_LOCAL_WORKSPACE_BYTES must be at least twice"),
    ("OPENMEDIA_LOCAL_WORK_DIR", "relative/dir", "OPENMEDIA_LOCAL_WORK_DIR must be an absolute path"),
    ("OPENMEDIA_LOCAL_WORK_DIR", "/tmp/openmedia", "OPENMEDIA_LOCAL_WORK_DIR must be outside OPENMEDIA_WORK_DIR"),
    ("OPENMEDIA_LOCAL_WORK_DIR", "/tmp/openmedia/inner", "OPENMEDIA_LOCAL_WORK_DIR must be outside OPENMEDIA_WORK_DIR"),
])
def test_local_setting_errors(tmp_path: Path, name: str, value: str, text: str) -> None:
    write_credentials(tmp_path)
    with pytest.raises(ConfigError, match=text):
        Settings.from_env(environment(tmp_path, **{name: value}))


def test_local_work_dir_not_inside_diagnostic_log_dir(tmp_path: Path) -> None:
    write_credentials(tmp_path)
    for work in ("/var/log/openmedia", "/var/log/openmedia/work"):
        with pytest.raises(ConfigError, match="OPENMEDIA_LOCAL_WORK_DIR must be outside OPENMEDIA_DIAGNOSTIC_LOG_DIR"):
            Settings.from_env(environment(
                tmp_path, OPENMEDIA_DIAGNOSTIC_LOG="1", OPENMEDIA_LOCAL_WORK_DIR=work))


def test_diagnostic_dir_must_not_be_inside_local_work_dir(tmp_path: Path) -> None:
    write_credentials(tmp_path)
    with pytest.raises(ConfigError, match="OPENMEDIA_DIAGNOSTIC_LOG_DIR must be outside"):
        Settings.from_env(environment(
            tmp_path, OPENMEDIA_DIAGNOSTIC_LOG="1", OPENMEDIA_LOCAL_WORK_DIR="/var/lib/w",
            OPENMEDIA_DIAGNOSTIC_LOG_DIR="/var/lib/w/logs"))


def test_credential_dir_must_be_absolute(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="OPENMEDIA_TELEGRAM_API_DIR must be an absolute path"):
        Settings.from_env(environment(tmp_path, OPENMEDIA_TELEGRAM_API_DIR="relative"))


def test_pre_011_style_env_with_credentials_is_valid_local(tmp_path: Path) -> None:
    write_credentials(tmp_path)
    settings = Settings.from_env(environment(
        tmp_path, OPENMEDIA_MAX_FILE_BYTES="50000000", OPENMEDIA_WORKSPACE_BYTES="134217728",
        OPENMEDIA_WORK_DIR="/tmp/openmedia", OPENMEDIA_MAX_WORKERS="2"))
    assert settings.delivery_mode is DeliveryMode.LOCAL
    assert settings.max_file_bytes == CAP


def test_shared_cap_above_hosted_ceiling_is_still_rejected(tmp_path: Path) -> None:
    write_credentials(tmp_path)
    with pytest.raises(ConfigError, match="OPENMEDIA_MAX_FILE_BYTES cannot exceed 50000000"):
        Settings.from_env(environment(tmp_path, OPENMEDIA_MAX_FILE_BYTES="536870912"))


@pytest.mark.parametrize(("api_id", "api_hash", "text"), [
    (API_ID, None, "TELEGRAM_API: api_id is present but api_hash is missing"),
    (None, API_HASH, "TELEGRAM_API: api_hash is present but api_id is missing"),
])
def test_exactly_one_file_is_an_error(tmp_path: Path, api_id: str | None, api_hash: str | None, text: str) -> None:
    write_credentials(tmp_path, api_id, api_hash)
    with pytest.raises(ConfigError) as caught:
        Settings.from_env(environment(tmp_path))
    assert str(caught.value) == text


@pytest.mark.parametrize(("api_id", "api_hash", "text"), [
    ("0", API_HASH, "TELEGRAM_API: api_id: invalid value"),
    ("12345678901", API_HASH, "TELEGRAM_API: api_id: invalid value"),
    ("12a", API_HASH, "TELEGRAM_API: api_id: invalid value"),
    ("", API_HASH, "TELEGRAM_API: api_id: invalid value"),
    ("１２３", API_HASH, "TELEGRAM_API: api_id: invalid value"),
    (API_ID, "0123456789ABCDEF0123456789abcdef", "TELEGRAM_API: api_hash: invalid value"),
    (API_ID, "abc", "TELEGRAM_API: api_hash: invalid value"),
    (API_ID, API_HASH + "0", "TELEGRAM_API: api_hash: invalid value"),
    (API_ID, API_HASH + "\n\n", "TELEGRAM_API: api_hash: invalid value"),
    (API_ID, "z" * 32, "TELEGRAM_API: api_hash: invalid value"),
])
def test_invalid_values_never_leak(tmp_path: Path, api_id: str, api_hash: str, text: str) -> None:
    write_credentials(tmp_path, api_id, api_hash)
    with pytest.raises(ConfigError) as caught:
        Settings.from_env(environment(tmp_path))
    assert str(caught.value) == text
    for secret in (api_id, api_hash, TOKEN):
        assert not secret or secret not in str(caught.value)


def test_trailing_newlines_are_accepted(tmp_path: Path) -> None:
    write_credentials(tmp_path, API_ID + "\n", API_HASH + "\r\n")
    settings = Settings.from_env(environment(tmp_path))
    assert settings.telegram_api == TelegramApiCredential(api_id=API_ID, api_hash=API_HASH)


def test_non_ascii_oversized_nonregular_unreadable(tmp_path: Path) -> None:
    write_credentials(tmp_path, API_ID.encode(), API_HASH.encode() + b"\xff")
    with pytest.raises(ConfigError, match="^TELEGRAM_API: api_hash: invalid value$"):
        Settings.from_env(environment(tmp_path))
    (tmp_path / "api_hash").write_bytes(b"a" * 129)
    with pytest.raises(ConfigError, match="^TELEGRAM_API: api_hash: oversized file$"):
        Settings.from_env(environment(tmp_path))
    (tmp_path / "api_hash").unlink()
    (tmp_path / "api_hash").mkdir()
    with pytest.raises(ConfigError, match="^TELEGRAM_API: api_hash: nonregular file$"):
        Settings.from_env(environment(tmp_path))
    (tmp_path / "api_hash").rmdir()
    (tmp_path / "api_hash").write_text(API_HASH)
    (tmp_path / "api_hash").chmod(0)
    try:
        if (tmp_path / "api_hash").stat().st_mode & 0o777 == 0:
            import os
            if os.geteuid() != 0:
                with pytest.raises(ConfigError, match="^TELEGRAM_API: api_hash: unreadable file$"):
                    Settings.from_env(environment(tmp_path))
    finally:
        (tmp_path / "api_hash").chmod(0o600)


def test_credential_never_in_repr_or_str(tmp_path: Path) -> None:
    write_credentials(tmp_path)
    settings = Settings.from_env(environment(tmp_path))
    for text in (repr(settings), str(settings), repr(settings.telegram_api), str(settings.telegram_api)):
        assert API_HASH not in text
        assert API_ID not in text
        assert TOKEN not in text


def test_empty_local_limits_fall_back_to_their_defaults(tmp_path: Path) -> None:
    # Compose passes ${VAR:-} so an unset deploy.env line arrives as an empty string.
    write_credentials(tmp_path)
    settings = Settings.from_env(environment(
        tmp_path, OPENMEDIA_LOCAL_MAX_FILE_BYTES="", OPENMEDIA_LOCAL_WORKSPACE_BYTES=""))
    assert settings.max_file_bytes == CAP
    assert settings.workspace_bytes == 2 * CAP * 2
