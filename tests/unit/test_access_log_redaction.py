"""The uvicorn access log must never show OAuth one-time values (CLAUDE.md rule 5).

Interface assumed: `zyrox.common.log_redaction.RedactQueryFilter` (a logging.Filter) and the
API app attaching an instance to the `uvicorn.access` logger when `apps.api.main` is imported.
"""

import logging

import pytest

from zyrox.common.log_redaction import RedactQueryFilter

SENSITIVE = ["code", "state", "id_token", "access_token", "refresh_token", "error_description"]


def access_record(path: str) -> logging.LogRecord:
    """Shaped like uvicorn's access record: (client, method, full_path, http_version, status)."""
    return logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:5000", "GET", path, "1.1", 302),
        None,
    )


@pytest.mark.parametrize("name", SENSITIVE)
def test_each_sensitive_query_value_is_replaced(name: str) -> None:
    record = access_record(f"/api/v1/auth/google/callback?{name}=top-secret-value&keep=1")
    assert RedactQueryFilter().filter(record) is True
    line = record.getMessage()
    assert "top-secret-value" not in line
    assert f"{name}=REDACTED" in line
    assert "keep=1" in line
    assert "/api/v1/auth/google/callback?" in line
    assert line.endswith("302")


def test_the_callback_line_keeps_the_path_and_other_params() -> None:
    record = access_record("/api/v1/auth/google/callback?code=4%2F0Abc-xyz&state=st4te&scope=email")
    RedactQueryFilter().filter(record)
    line = record.getMessage()
    assert "4%2F0Abc" not in line and "st4te" not in line
    assert "code=REDACTED" in line and "state=REDACTED" in line
    assert "scope=email" in line
    assert "127.0.0.1:5000" in line and "HTTP/1.1" in line


def test_a_line_without_a_query_is_untouched() -> None:
    record = access_record("/api/v1/health")
    assert RedactQueryFilter().filter(record) is True
    assert record.getMessage() == '127.0.0.1:5000 - "GET /api/v1/health HTTP/1.1" 302'


def test_similar_parameter_names_are_not_redacted() -> None:
    record = access_record("/x?zipcode=560001&statement=keep&code=gone")
    RedactQueryFilter().filter(record)
    line = record.getMessage()
    assert "zipcode=560001" in line and "statement=keep" in line and "code=REDACTED" in line


def test_a_plain_message_record_is_redacted_too() -> None:
    record = logging.LogRecord(
        "uvicorn.access", logging.INFO, __file__, 1, "GET /cb?code=abc123&x=1", None, None
    )
    RedactQueryFilter().filter(record)
    assert "abc123" not in record.getMessage() and "x=1" in record.getMessage()


def test_the_api_app_attaches_the_filter_to_the_uvicorn_access_logger() -> None:
    import apps.api.main  # noqa: F401  (importing the app installs the filter)

    record = access_record("/api/v1/auth/google/callback?code=leaky-code&state=leaky-state&a=b")
    logging.getLogger("uvicorn.access").filter(record)
    line = record.getMessage()
    assert "leaky-code" not in line and "leaky-state" not in line and "a=b" in line
    assert any(
        isinstance(f, RedactQueryFilter) for f in logging.getLogger("uvicorn.access").filters
    )


# ---- RED-AUDIT PR c: the mail search text can be an email address or a phone number ------------


@pytest.mark.parametrize(
    "value",
    [
        "asha.demo@mail.example.test",
        "asha.demo%40mail.example.test",
        "98765%2043210",
        "%2B919876543210",
        "98765+43210",
    ],
)
def test_the_mail_search_text_is_redacted_in_the_access_log(value: str) -> None:
    record = access_record(f"/api/v1/messages?q={value}&limit=20&topic=Refunds")
    assert RedactQueryFilter().filter(record) is True
    line = record.getMessage()
    assert value not in line and "q=REDACTED" in line
    assert "limit=20" in line and "topic=Refunds" in line
    assert "/api/v1/messages?" in line and line.endswith("302")


def test_q_is_in_the_sensitive_list_and_q_in_any_position_is_redacted() -> None:
    from zyrox.common.log_redaction import SENSITIVE_PARAMS

    assert "q" in SENSITIVE_PARAMS
    record = access_record("/api/v1/messages?limit=5&q=9876543210")
    RedactQueryFilter().filter(record)
    assert "9876543210" not in record.getMessage() and "limit=5" in record.getMessage()


def test_names_that_only_end_in_q_or_start_with_q_are_not_redacted() -> None:
    record = access_record("/x?sq=keep1&qty=keep2&q=gone")
    RedactQueryFilter().filter(record)
    line = record.getMessage()
    assert "sq=keep1" in line and "qty=keep2" in line and "q=REDACTED" in line


def test_the_api_app_redacts_the_mail_search_text_through_the_uvicorn_access_logger() -> None:
    import apps.api.main  # noqa: F401

    record = access_record("/api/v1/messages?q=asha.demo@mail.example.test")
    logging.getLogger("uvicorn.access").filter(record)
    assert "asha.demo" not in record.getMessage()
