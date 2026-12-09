"""Which function runs which kind of job. Each milestone registers its own here."""

from sqlalchemy import Engine

from zyrox.common.storage import ObjectStore
from zyrox.connectors import gmail
from zyrox.connectors.sync import make_handler as imap_handler
from zyrox.preprocess import make_handler as preprocess_handler
from zyrox.queue import Handler
from zyrox.retention import make_handler as retention_handler
from zyrox.spam import make_handler as spam_handler


def build_handlers(engine: Engine, store: ObjectStore) -> dict[str, Handler]:
    return {
        "preprocess": preprocess_handler(store),
        "spam_check": spam_handler(store),
        "imap_sync": imap_handler(engine, store),
        "gmail_sync": gmail.make_sync_handler(engine, store),
        "gmail_watch": gmail.make_watch_handler(engine),
        "retention_purge": retention_handler(engine, store),
    }
