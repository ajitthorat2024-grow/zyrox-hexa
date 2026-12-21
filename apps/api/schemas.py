"""Request and response shapes of the dashboard API (docs/03-api-contract.md)."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StrictBool, StrictInt

Role = Literal["admin", "supervisor", "agent", "reviewer", "ml_lead"]
Range = Literal["today", "7d", "30d"]
Channel = Literal["email", "chat"]
MessageStatus = Literal["auto_replied", "waiting_approval", "with_person"]
SpamReason = Literal["spam", "phishing", "virus", "auto_reply", "bounce", "newsletter"]
ChatStatus = Literal["ai", "waiting_person", "agent", "resolved"]
AuditResult = Literal["auto_replied", "approved", "blocked"]
DocStatus = Literal["indexing", "waiting_approval", "approved", "retired", "failed"]
ConnectorGroup = Literal["email", "chat", "customer_data", "alerts"]
PolicyMode = Literal["auto_send", "draft", "person"]


class Money(BaseModel):
    amount: str
    currency: str = "INR"


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None = None


class Problem(BaseModel):
    """RFC 9457 problem details."""

    type: str
    title: str
    status: int
    detail: str
    code: str
    unmatched: list[str] | None = None


# --- Auth ---------------------------------------------------------------


class LoginRequest(BaseModel):
    email: str
    password: str
    remember: bool = False


class LoginResponse(BaseModel):
    mfa_required: bool
    # True for an admin who has not set up an authenticator app yet: the next step is enrolling.
    enrollment_required: bool = False


class MfaRequest(BaseModel):
    code: str


class EnrollmentStart(BaseModel):
    secret: str
    uri: str
    qr_data_uri: str


class AuthProviders(BaseModel):
    google: bool


class ForgotPasswordRequest(BaseModel):
    email: str


class User(BaseModel):
    id: str
    name: str
    email: str
    role: Role


class Tenant(BaseModel):
    id: str
    name: str


class Me(BaseModel):
    user: User
    tenant: Tenant
    permissions: list[str]


# --- Overview -----------------------------------------------------------


class OverviewStats(BaseModel):
    emails_received: int
    emails_delta_pct: float
    chats_answered: int
    chat_first_words_ms_avg: int
    ai_answered_pct: float
    waiting_for_approval: int


class HourCount(BaseModel):
    hour: int
    messages: int


class HourlyStats(BaseModel):
    hours: list[HourCount]


class OutcomeStats(BaseModel):
    ai_answered: int
    sent_to_person: int
    blocked: int


class AiHealth(BaseModel):
    """Every field is null when it is not measured: the API never invents a 0."""

    gold_accuracy_pct: float | None
    avg_email_reply_s: float | None
    guardrail_blocks_today: int | None
    model_version: str | None
    drift: Literal["normal", "warning", "alert"] | None
    gpu_cost_today: Money | None
    gpu_budget_today: Money | None


# --- Inbox --------------------------------------------------------------


class MessageSummary(BaseModel):
    id: str
    from_name: str
    from_email: str
    subject: str
    received_at: datetime
    topic: str
    status: MessageStatus
    has_attachments: bool
    ai_state: Literal["done", "waiting_for_ai"] = "done"  # waiting: the AI could not be reached


class Attachment(BaseModel):
    id: str
    name: str
    mime: str
    scan: Literal["clean", "infected", "pending"]


class Entity(BaseModel):
    type: str
    value: str


MailboxType = Literal["company", "personal"]


class Classification(BaseModel):
    topic: str
    intent: str
    entities: list[Entity]
    confidence: float
    method: Literal["rule", "ml", "llm"]
    needs_person: bool = False
    reason: str = ""
    corrected: bool = False
    action_level: Literal["action_needed", "info_only", "promotional"] | None = None
    agreement: int | None = None  # how many of the model runs agreed
    runs: int | None = None  # 1 (not borderline) or 3 (two more samples were taken)


class CustomerRefund(BaseModel):
    refund_id: str
    amount: Decimal
    currency: str
    status: str
    expected_by: datetime | None


class CustomerMatch(BaseModel):
    """Fetched live from the client's system for each view; never stored (ADR-0023)."""

    id: str | None
    display: str
    match_method: str
    summary: str
    owner_verified: bool = False
    refund: CustomerRefund | None = None


class Reply(BaseModel):
    state: Literal["sent", "draft", "none"]
    body: str
    sent_at: datetime | None = None


class AssistNotes(BaseModel):
    """What the assistant wrote for mail that needs the owner. The reply is a draft: never sent."""

    summary: str
    why_it_matters: str
    due_date: date | None = None
    draft_reply: str
    draft_only: bool = True


class LlmCall(BaseModel):
    """One model call: numbers and names only, never mail text."""

    at: datetime
    prompt: str
    prompt_version: int
    model: str
    mailbox_type: MailboxType
    latency_ms: int
    tokens_in: int
    tokens_out: int
    agreement: int | None = None
    result: Literal["ok", "invalid", "unavailable"]
    retries: int


class AiOps(BaseModel):
    classified_24h: int
    auto_share: float | None = None  # 0 to 1: settled without a person
    latency_p95_ms: int | None = None
    error_rate: float | None = None  # 0 to 1: failed model calls
    eval_accuracy: float | None = None  # 0 to 1: the last evaluation
    eval_labelled: int = 0
    pii_redacted_24h: int  # items hidden before the AI read the text: a count, never the text
    pii_by_class_24h: dict[str, int]  # class name (email, phone, name ...) -> items hidden
    recent_calls: list[LlmCall]


class EvalScore(BaseModel):
    """Right and total for one kind of labelled email."""

    correct: int
    total: int


class EvalTopic(BaseModel):
    topic: str
    correct: int
    total: int


class EvalMethod(BaseModel):
    method: str
    correct: int
    total: int


class EvalMistake(BaseModel):
    """How often a real topic was answered as another topic. Names and a number only."""

    label: str
    predicted: str
    count: int


class EvalRun(BaseModel):
    """One saved accuracy check: counts only, never mail text (ADR-0017, ADR-0022)."""

    id: int
    at: datetime
    model: str | None = None
    prompt_version: int | None = None
    labelled: int
    correct: int
    accuracy: float  # 0 to 1
    human: EvalScore
    synthetic: EvalScore
    held_out: EvalScore
    flagged_for_person: int
    avg_seconds: float | None = None
    by_method: list[EvalMethod]
    per_topic: list[EvalTopic]
    top_mistakes: list[EvalMistake]
    backfilled: bool


class EvalRuns(BaseModel):
    runs: list[EvalRun]


class Digest(BaseModel):
    needs_you: int
    info_only: int
    promotional: int
    unsorted: int


class MessageDetail(MessageSummary):
    body_text: str
    attachments: list[Attachment]
    mailbox_type: MailboxType = "company"
    assist: AssistNotes | None = None
    classification: Classification | None  # empty until the message is classified
    customer: CustomerMatch | None
    reply: Reply | None
    trace_id: str


class SignedUrl(BaseModel):
    url: str
    expires_at: datetime


class CorrectionRequest(BaseModel):
    field: Literal["topic", "intent"]
    new_value: str
    reason: str


class ReasonRequest(BaseModel):
    reason: str


# --- Needs approval -----------------------------------------------------


class ReviewItem(BaseModel):
    id: str
    customer_name: str
    channel: Channel
    subject: str
    reason_code: str
    reason_text: str
    age_s: int
    version: int


class ReviewMessage(BaseModel):
    from_email: str
    body_text: str


class Draft(BaseModel):
    body: str | None  # null when unavailable or no draft was written
    state: Literal["draft", "person", "none"]
    unavailable: bool


class Fact(BaseModel):
    label: str
    value: str | None  # null when the draft is unavailable
    source: str


class QuotedDocument(BaseModel):
    doc: str
    version: str
    section: str


class GuardrailCheck(BaseModel):
    gate: str
    name: str
    passed: bool


class DraftFact(BaseModel):
    """A fact in a draft. `value` is null when the draft is unavailable."""

    label: str
    value: str | None
    source: str


class MessageDraft(BaseModel):
    """The draft of one message, filled live from the customer's record. Read only, never sent."""

    state: Literal["draft", "person", "none"]
    draft_only: Literal[True]
    review_status: str | None
    mode: Literal["draft", "person"] | None
    reason_code: str | None
    reason_text: str
    confidence: float | None
    intent: str | None
    topic: str | None
    policy_version: int | None
    template_id: str | None
    template_version: int | None
    unavailable: bool
    body: str | None
    facts: list[DraftFact]
    checks: list[GuardrailCheck]
    trace_id: str | None


class ReviewItemDetail(ReviewItem):
    confidence: float | None  # null when nothing was measured, never 0
    trace_id: str
    message: ReviewMessage
    draft: Draft
    facts: list[Fact]
    documents: list[QuotedDocument]
    checks: list[GuardrailCheck]


class ApproveRequest(BaseModel):
    body: str | None = None
    version: int


class RejectRequest(BaseModel):
    reason: str
    version: int


class AssignRequest(BaseModel):
    user_id: str | None = None
    team_id: str | None = None
    version: int


class PendingCount(BaseModel):
    pending: int


# --- Spam ---------------------------------------------------------------


class SpamItem(BaseModel):
    id: str
    from_email: str
    subject: str
    reason: SpamReason
    score: float | None
    received_at: datetime
    trace_id: str


class SpamStats(BaseModel):
    stopped_today: int
    released_7d: int
    viruses_today: int


class BlockSenderRequest(BaseModel):
    scope: Literal["address", "domain"]


# --- Chats --------------------------------------------------------------


class Conversation(BaseModel):
    id: str
    customer_name: str
    last_text: str
    last_at: datetime
    status: ChatStatus


class ConversationStats(BaseModel):
    live: int
    waiting_person: int


class ChatMessage(BaseModel):
    id: str
    role: Literal["customer", "ai", "agent"]
    author: str
    text: str
    sources: list[str]
    at: datetime


class ChatCustomer(BaseModel):
    email: str
    customer_since: str
    orders: int
    open_order: str | None
    mood: str


class ConversationDetail(Conversation):
    messages: list[ChatMessage]
    customer: ChatCustomer
    assigned_agent: str | None
    trace_id: str


class ChatReplyRequest(BaseModel):
    text: str


# --- Audit --------------------------------------------------------------


class AuditEvent(BaseModel):
    id: str
    at: datetime
    channel: Channel
    customer: str
    topic: str
    result: AuditResult
    result_text: str
    trace_id: str


class TraceStep(BaseModel):
    name: str
    detail: str
    offset_ms: int
    status: Literal["info", "ok", "ai", "blocked", "sent"]
    gate: str | None = None


class Trace(BaseModel):
    trace_id: str
    customer: str
    topic: str
    started_at: datetime
    total_ms: int
    steps: list[TraceStep]
    model_version: str
    policy_version: str
    manifest_id: str
    kms_key_alias: str


# --- Knowledge ----------------------------------------------------------


class KbDocument(BaseModel):
    id: str
    name: str
    kind: str
    note: str
    version: str
    owner: str
    used_30d: int
    status: DocStatus


class AddLinkRequest(BaseModel):
    url: str


class TestQueryRequest(BaseModel):
    question: str


class AnswerSource(BaseModel):
    doc: str
    version: str
    section: str
    score: float


class TestQueryResponse(BaseModel):
    answer: str | None
    sources: list[AnswerSource]


# --- Connectors ---------------------------------------------------------


class CatalogEntry(BaseModel):
    type: str
    group: ConnectorGroup
    name: str
    description: str
    status: Literal["available", "soon"]


class ChannelAccount(BaseModel):
    id: str
    type: str
    display: str
    status: Literal["connected", "failing"]
    detail: str
    last_sync_at: datetime | None


class CustomerSource(BaseModel):
    id: str
    type: str
    display: str
    status: Literal["connected", "failing", "pending"]
    detail: str
    customer_count: int | None
    last_sync_at: datetime | None


class NewChannelAccount(BaseModel):
    type: Literal["google", "imap_smtp", "ses", "chat_widget", "own_bot", "slack", "email_alerts"]
    config: dict[str, str]


class NewCustomerSource(BaseModel):
    type: Literal["postgres", "mysql", "sqlserver", "rest", "csv"]
    config: dict[str, str]
    mapping: dict[str, str]


class ConnectorTest(BaseModel):
    ok: bool
    detail: str


class SourceCheck(BaseModel):
    name: Literal["connect", "read_only", "sample_lookup"]
    passed: bool


class SourceTestResult(BaseModel):
    """Counts and pass or fail only: never a secret or a customer value."""

    ok: bool
    checks: list[SourceCheck]
    customer_count: int | None
    status: Literal["active", "failed"]


class ApiKey(BaseModel):
    api_key: str


# --- Settings -----------------------------------------------------------


class KillSwitch(BaseModel):
    paused: StrictBool


class TopicRule(BaseModel):
    topic: str
    mode: PolicyMode
    min_confidence: float
    max_amount: Money | None = None


class PolicyProposal(BaseModel):
    id: str
    proposed_by: str
    proposed_by_id: str
    created_on: date
    topics: list[TopicRule]


class Policy(BaseModel):
    version: int
    topics: list[TopicRule]
    pending: PolicyProposal | None = None


class NewPolicyProposal(BaseModel):
    topics: list[TopicRule]


class ProposalResult(BaseModel):
    version: int
    needs_second_approval: bool


class InviteRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    role: Role


class UserPatch(BaseModel):
    role: Role


class InviteResult(BaseModel):
    user: User
    invite_link: str
    expires_at: datetime


class DataSettings(BaseModel):
    retention_days: int
    max_auto_replies_per_hour: int
    region: str
    kms_key_alias: str


class DataSettingsPatch(BaseModel):
    """Whole numbers only. `region` and `kms_key_alias` are read-only: a body that names them
    has them dropped."""

    retention_days: Annotated[StrictInt, Field(ge=7, le=90)]
    max_auto_replies_per_hour: Annotated[StrictInt, Field(ge=0, le=2000)]
