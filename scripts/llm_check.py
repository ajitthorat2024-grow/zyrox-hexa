"""Check the configured model end to end: `python -m scripts.llm_check`.

Sends the `ping` prompt through the same client the pipeline uses and prints the mode, the model
and how long it took. Exit 0 only if the model answered with valid JSON. Prints no mail text.
"""

import sys
import time

from pydantic import BaseModel

from zyrox.common.config import get_settings
from zyrox.llm import LlmOutputInvalid, LlmUnavailable, fence, get_client


class Ping(BaseModel):
    ok: bool
    echo: str


def main() -> int:
    settings = get_settings()
    print(f"mode={settings.llm_mode} model={settings.llm_model} url={settings.llm_base_url}")
    started = time.monotonic()
    try:
        answer = get_client(settings).complete_json(
            "ping", {"note": fence("hello from the check script", "note")}, Ping
        )
    except (LlmUnavailable, LlmOutputInvalid) as error:
        print(f"FAILED: {error}")
        return 1
    print(f"ok={answer.ok} echo={answer.echo} in {time.monotonic() - started:.1f}s")
    return 0 if answer.ok else 1


if __name__ == "__main__":
    sys.exit(main())
