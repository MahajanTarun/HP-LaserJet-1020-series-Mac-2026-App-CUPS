from __future__ import annotations

import json
import logging

from print_host.logging import JsonFormatter, RedactionFilter, redact


def test_redacts_session_tokens_paths_and_secret_assignments() -> None:
    token = "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"
    message = f"token={token} path=/s/{token} mock=/mock-pay/{token}"
    result = redact(message)
    assert token not in result
    assert "/s/" not in result
    assert "/mock-pay/" not in result
    assert "[redacted]" in result


def test_bearer_and_password_forms_are_redacted() -> None:
    assert "hunter2" not in redact("password: hunter2")
    assert "abcdef" not in redact("Authorization=abcdef")


def test_json_formatter_never_emits_the_raw_message() -> None:
    token = "Z" * 40
    record = logging.LogRecord(
        name="print_host.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="session %s opened at /s/%s",
        args=(token, token),
        exc_info=None,
    )
    RedactionFilter().filter(record)
    payload = json.loads(JsonFormatter().format(record))
    assert token not in json.dumps(payload)
    assert payload["message"].count("[redacted]") == 2
    assert payload["level"] == "INFO"
    assert payload["service"] == "print-host"
