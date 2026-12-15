"""The read-only checks run on a customer source (ADR-0023), shared by the API and the demo seed."""

import logging
from typing import Literal

from zyrox.customer.connector import CustomerConnector, ReadOnlyViolation

Check = Literal["connect", "read_only", "sample_lookup"]
CHECKS: tuple[Check, ...] = ("connect", "read_only", "sample_lookup")

log = logging.getLogger("zyrox.customer")


def run_checks(connector: CustomerConnector) -> tuple[dict[Check, bool], int | None]:
    """connect, read_only, sample_lookup, in that order; a check that cannot run has failed."""
    result = dict.fromkeys(CHECKS, False)
    try:
        connector.prove_read_only()  # the first thing that really talks to the system
        result["connect"] = result["read_only"] = True
    except ReadOnlyViolation:
        result["connect"] = True
    except Exception as error:
        log.warning("customer_source_connect_failed error=%s", type(error).__name__)
    if not result["read_only"]:
        return result, None
    try:
        count = connector.customer_count()
    except Exception as error:
        log.warning("customer_source_sample_failed error=%s", type(error).__name__)
        return result, None
    result["sample_lookup"] = True
    return result, count
