"""Which function runs which kind of job. Each milestone registers its own here."""

from zyrox.queue import Handler

HANDLERS: dict[str, Handler] = {}
