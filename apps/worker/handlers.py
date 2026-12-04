"""Which function runs which kind of job. Each milestone registers its own here."""

from zyrox.common.storage import ObjectStore
from zyrox.preprocess import make_handler as preprocess_handler
from zyrox.queue import Handler
from zyrox.spam import make_handler as spam_handler


def build_handlers(store: ObjectStore) -> dict[str, Handler]:
    return {
        "preprocess": preprocess_handler(store),
        "spam_check": spam_handler(store),
    }
