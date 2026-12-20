"""The list of connectors the Connectors screen offers (GET /connectors/catalog).

A static list: no tenant data, no secrets. `status` says what works today. Only Google Workspace
(read only, draft only: ADR-0012) and the read-only PostgreSQL customer connector are "available";
everything else is "soon" so we never promise a client something that is not built. Changing what
is offered is a one-line change per entry below.
"""

from dataclasses import dataclass
from typing import Literal

Group = Literal["email", "chat", "customer_data", "alerts"]
Status = Literal["available", "soon"]


@dataclass(frozen=True)
class CatalogItem:
    type: str
    group: Group
    name: str
    description: str
    status: Status


CATALOG: tuple[CatalogItem, ...] = (
    CatalogItem(
        "google",
        "email",
        "Google Workspace",
        "Read your Gmail mailboxes and prepare draft replies for your team.",
        "available",
    ),
    CatalogItem(
        "imap_smtp",
        "email",
        "Your own mail server",
        "Any IMAP or SMTP server. Good for companies that host their own mail.",
        "soon",
    ),
    CatalogItem(
        "ses",
        "email",
        "Amazon SES",
        "Receive and send through AWS email, kept in the Mumbai region.",
        "soon",
    ),
    CatalogItem(
        "chat_widget",
        "chat",
        "MailDesk AI chat widget",
        "Add one line of code to your site. Same knowledge and rules as email.",
        "soon",
    ),
    CatalogItem(
        "own_bot",
        "chat",
        "Your own chatbot",
        "Already have a bot? Send its messages to MailDesk AI by API and get answers back.",
        "soon",
    ),
    CatalogItem(
        "whatsapp",
        "chat",
        "WhatsApp",
        "WhatsApp Business messages. Planned for phase 2.",
        "soon",
    ),
    CatalogItem(
        "postgres",
        "customer_data",
        "PostgreSQL",
        "Orders and refunds database, read only. New customers are picked up automatically.",
        "available",
    ),
    CatalogItem(
        "mysql",
        "customer_data",
        "MySQL",
        "Connect a read-only user or a replica.",
        "soon",
    ),
    CatalogItem(
        "sqlserver",
        "customer_data",
        "SQL Server",
        "Connect a read-only user or a replica.",
        "soon",
    ),
    CatalogItem(
        "rest",
        "customer_data",
        "REST API",
        "Point MailDesk AI at your own customer API, for example a CRM.",
        "soon",
    ),
    CatalogItem(
        "csv",
        "customer_data",
        "File upload",
        "Upload a CSV or Excel file daily if you have no database link.",
        "soon",
    ),
    CatalogItem(
        "slack",
        "alerts",
        "Slack",
        "Post to a channel when a message waits more than 30 minutes.",
        "soon",
    ),
    CatalogItem(
        "email_alerts",
        "alerts",
        "Email alerts",
        "Daily summary and urgent alerts to the team inbox.",
        "soon",
    ),
)
