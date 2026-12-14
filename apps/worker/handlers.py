"""Which function runs which kind of job. Each milestone registers its own here."""

from sqlalchemy import Engine

from zyrox.classify import make_handler as classify_handler
from zyrox.classify.assist import make_handler as assist_handler
from zyrox.classify.fast import make_handler as fast_handler
from zyrox.common.storage import ObjectStore
from zyrox.compose.service import make_handler as compose_handler
from zyrox.connectors import gmail
from zyrox.connectors.sync import make_handler as imap_handler
from zyrox.customer.service import make_handler as customer_handler
from zyrox.llm import Embedder, LlmClient, get_client, get_embedder
from zyrox.preprocess import make_handler as preprocess_handler
from zyrox.queue import Handler
from zyrox.retention import make_handler as retention_handler
from zyrox.spam import make_handler as spam_handler


def build_handlers(
    engine: Engine,
    store: ObjectStore,
    llm: LlmClient | None = None,
    embedder: Embedder | None = None,
) -> dict[str, Handler]:
    model = llm or get_client()
    embeddings = embedder or get_embedder()
    return {
        "preprocess": preprocess_handler(store),
        "spam_check": spam_handler(store),
        "classify": classify_handler(engine, store, model, embedder=embeddings),
        "assist": assist_handler(engine, store, model),
        "customer_link": customer_handler(engine, store),
        "compose": compose_handler(engine),
        "train_fast_tier": fast_handler(engine),
        "imap_sync": imap_handler(engine, store),
        "gmail_sync": gmail.make_sync_handler(engine, store),
        "gmail_watch": gmail.make_watch_handler(engine),
        "retention_purge": retention_handler(engine, store),
    }
