/**
 * A pretend backend for demos and tests, until the real API exists. State resets on page reload.
 *
 * Tests can set localStorage "zyrox_mock_scenario" to: empty | error | slow | conflict | one-run | no-live | customer-down | real |
 * raw-order-id | kill-switch-error | kill-switch-flaky | review-list-error | evals-newest-no-split | evals-no-split.
 * real: the same API answers as the default, but the page leaves out the mock-only sample labels (see lib/sample.ts).
 * no-live: /ai-ops has no classify call, so the live prompt version is unknown.
 */

import { delay } from "msw";
import { http, HttpResponse } from "msw/http";

import type { Schemas } from "@/api/client";

import * as seed from "./seed";

export const SESSION_KEY = "zyrox_mock_user";
export const SCENARIO_KEY = "zyrox_mock_scenario";

const PERMISSIONS: Record<Schemas["User"]["role"], string[]> = {
  admin: [
    "approvals:decide",
    "messages:escalate",
    "messages:correct",
    "spam:release",
    "spam:block",
    "chats:handle",
    "audit:read",
    "audit:export",
    "knowledge:upload",
    "knowledge:approve",
    "connectors:manage",
    "settings:manage",
    "team:read",
    "ai:read",
  ],
  supervisor: ["approvals:assign", "audit:read", "audit:export", "knowledge:upload", "team:read"],
  agent: [
    "approvals:decide",
    "messages:escalate",
    "messages:correct",
    "spam:release",
    "chats:handle",
  ],
  reviewer: ["messages:correct"],
  ml_lead: [],
};

const db = {
  messages: seed.seedMessages(),
  reviews: seed.seedReviews(),
  spam: seed.seedSpam(),
  released: 3,
  chats: seed.seedChats(),
  documents: seed.seedDocuments(),
  accounts: seed.seedChannelAccounts(),
  sources: seed.seedCustomerSources(),
  users: [...seed.users],
  policy: seed.seedPolicy(),
  killSwitch: false,
  data: { ...seed.dataSettings },
  failedLogins: 0,
  pendingEmail: "",
  nextId: 100,
};

const newId = (prefix: string) => `${prefix}${db.nextId++}`;
const scenario = () => localStorage.getItem(SCENARIO_KEY);
/** Counts kill-switch reads, so "kill-switch-flaky" fails only the first one. MSW state resets on every page load. */
let killSwitchReads = 0;
const noSplit = { correct: 0, total: 0 };
const withoutSplits = (run: Schemas["EvalRun"]): Schemas["EvalRun"] => ({
  ...run,
  held_out: noSplit,
  synthetic: noSplit,
  human: noSplit,
});
/** In "auth" mode the server decides who is signed in, so the sample data uses a fixed admin. */
const REAL_AUTH = process.env.NEXT_PUBLIC_API_MOCKING === "auth";
const currentUser = () =>
  REAL_AUTH
    ? db.users[0]
    : db.users.find((user) => user.email === localStorage.getItem(SESSION_KEY));
const me = (user: Schemas["User"]): Schemas["Me"] => ({
  user,
  tenant: seed.tenant,
  permissions: PERMISSIONS[user.role],
});

function problem(status: number, code: string, detail: string, unmatched?: string[]) {
  return HttpResponse.json(
    { type: "about:blank", title: code, status, detail, code, unmatched },
    { status },
  );
}
const notFound = () => problem(404, "not_found", "We could not find that.");
const done = () => new HttpResponse(null, { status: 204 });
/** True when nobody else is an admin, so this person cannot be demoted or removed. */
const onlyAdmin = (id: string) => !db.users.some((u) => u.role === "admin" && u.id !== id);

/** Cursor paging: the cursor is the index of the next item. */
function page<T>(items: T[], url: URL) {
  const start = Number(url.searchParams.get("cursor") ?? 0);
  const end = start + Number(url.searchParams.get("limit") ?? 50);
  const list = scenario() === "empty" ? [] : items.slice(start, end);
  return HttpResponse.json({ items: list, next_cursor: end < items.length ? String(end) : null });
}

interface Context {
  url: URL;
  params: Record<string, string>;
  body: <T>() => Promise<T>;
  user: Schemas["User"];
}

type Method = "get" | "post" | "put" | "patch" | "delete";

/** A route that needs a signed-in user, with the test scenarios applied. */
function route(
  method: Method,
  path: string,
  resolve: (context: Context) => Response | Promise<Response>,
  open = false,
) {
  return http[method](`*/api/v1${path}`, async ({ request, params }) => {
    await delay(scenario() === "slow" ? 3000 : 60);
    const user = currentUser();
    if (!open && !user) return problem(401, "not_signed_in", "Please sign in.");
    if (!open && scenario() === "error" && path !== "/me") {
      return problem(500, "server_error", "The server had a problem. Please try again.");
    }
    return resolve({
      url: new URL(request.url),
      params: params as Record<string, string>,
      body: <T>() => request.json() as Promise<T>,
      user: user as Schemas["User"],
    });
  });
}

const pendingReviews = () => db.reviews.filter((item) => item.status === "pending");

function reviewSummary(item: seed.ReviewSeed): Schemas["ReviewItem"] {
  const { id, customer_name, channel, subject, reason_code, reason_text, age_s, version } = item;
  return { id, customer_name, channel, subject, reason_code, reason_text, age_s, version };
}

/** Amounts, order numbers and dates in `text` that appear nowhere in the allowed sources. */
function unmatchedFacts(text: string, sources: string[]): string[] {
  const facts =
    text.match(
      /₹\s?[\d,]+|#\d+|\b\d{1,2} (?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\b/g,
    ) ?? [];
  const known = sources.join(" ");
  return [...new Set(facts.filter((fact) => !known.includes(fact)))];
}

function decide(id: string, version: number) {
  const item = db.reviews.find((candidate) => candidate.id === id);
  if (!item) return { failure: notFound() };
  if (scenario() === "conflict" || item.status !== "pending" || item.version !== version) {
    return { failure: problem(409, "already_handled", "Already handled by Rahul Verma.") };
  }
  return { item };
}

const summaryOfChat = (chat: Schemas["ConversationDetail"]): Schemas["Conversation"] => {
  const { id, customer_name, last_text, last_at, status } = chat;
  return { id, customer_name, last_text, last_at, status };
};

function filterAudit(url: URL) {
  const channel = url.searchParams.get("channel");
  const result = url.searchParams.get("result");
  const q = url.searchParams.get("q")?.toLowerCase();
  return seed.auditEvents.filter(
    (event) =>
      (!channel || event.channel === channel) &&
      (!result || event.result === result) &&
      (!q || event.customer.toLowerCase().includes(q) || event.trace_id.includes(q)),
  );
}

/** Items still indexing become ready for approval a moment later. */
function documents() {
  for (const document of db.documents) {
    if (document.status === "indexing" && Date.now() > (document.ready_at ?? 0)) {
      document.status = "waiting_approval";
    }
  }
  return db.documents;
}

function addDocument(name: string, kind: string, owner: string) {
  const versions = db.documents.filter((document) => document.name === name).length;
  const document: seed.DocumentSeed = {
    id: newId("d"),
    name,
    kind,
    note: "just uploaded",
    version: `v${versions + 1}`,
    owner: owner.split(" ")[0] ?? owner,
    used_30d: 0,
    status: "indexing",
    ready_at: Date.now() + 1500,
  };
  db.documents.unshift(document);
  return HttpResponse.json(document);
}

const KB_ANSWERS = [
  {
    match: /return|shoe/i,
    doc: "Returns policy",
    section: "section 3.2 (footwear)",
    score: 0.89,
    answer:
      "Shoes can be returned within 30 days of delivery if they are unworn and in the original box. So yes, 15 days is fine.",
  },
  {
    match: /refund/i,
    doc: "Refund policy",
    section: "section 2.3",
    score: 0.86,
    answer: "Refunds go back to the original payment method within 5 to 7 working days.",
  },
  {
    match: /install/i,
    doc: "Installation policy",
    section: "section 1",
    score: 0.82,
    answer: "Standard installation is free, and a technician visits within 48 hours of delivery.",
  },
];

/** Loosening a rule needs a second admin. */
function isRisky(before: Schemas["TopicRule"][], after: Schemas["TopicRule"][]) {
  return after.some((rule) => {
    const old = before.find((candidate) => candidate.topic === rule.topic);
    if (!old) return true;
    return (
      (rule.mode === "auto_send" && old.mode !== "auto_send") ||
      rule.min_confidence < old.min_confidence ||
      Number(rule.max_amount?.amount ?? Infinity) > Number(old.max_amount?.amount ?? Infinity)
    );
  });
}

export const handlers = [
  // ---- Sign in -----------------------------------------------------------
  route(
    "post",
    "/auth/login",
    async ({ body }) => {
      const { email, password } = await body<Schemas["LoginRequest"]>();
      if (db.failedLogins >= 5)
        return problem(423, "locked", "Too many tries. Your account is locked for 15 minutes.");
      if (!email.endsWith("@acme-retail.example")) {
        return problem(
          403,
          "wrong_tenant",
          "That email domain does not belong to any MailDesk AI workspace.",
        );
      }
      if (!db.users.some((user) => user.email === email) || password === "wrong") {
        db.failedLogins += 1;
        return problem(401, "bad_credentials", "The email or password is not right.");
      }
      db.failedLogins = 0;
      db.pendingEmail = email;
      return HttpResponse.json({ mfa_required: true });
    },
    true,
  ),
  route(
    "post",
    "/auth/mfa/verify",
    async ({ body }) => {
      const { code } = await body<Schemas["MfaRequest"]>();
      const user = db.users.find((candidate) => candidate.email === db.pendingEmail);
      if (!user || !/^\d{6}$/.test(code) || code === "000000") {
        return problem(401, "bad_code", "That code is not right. Check your authenticator app.");
      }
      localStorage.setItem(SESSION_KEY, user.email);
      return HttpResponse.json(me(user));
    },
    true,
  ),
  route("post", "/auth/password/forgot", () => new HttpResponse(null, { status: 202 }), true),
  route(
    "post",
    "/auth/logout",
    () => {
      localStorage.removeItem(SESSION_KEY);
      return done();
    },
    true,
  ),
  route("get", "/me", ({ user }) => HttpResponse.json(me(user))),

  // ---- Overview ----------------------------------------------------------
  route("get", "/stats/overview", ({ url }) => {
    const data = seed.overviewByRange[url.searchParams.get("range") ?? "today"]!;
    const empty = {
      emails_received: 0,
      emails_delta_pct: 0,
      chats_answered: 0,
      chat_first_words_ms_avg: 0,
      ai_answered_pct: 0,
      waiting_for_approval: 0,
    };
    return HttpResponse.json(
      scenario() === "empty"
        ? empty
        : { ...data.stats, waiting_for_approval: pendingReviews().length },
    );
  }),
  route("get", "/stats/hourly", () =>
    HttpResponse.json({ hours: scenario() === "empty" ? [] : seed.hourly }),
  ),
  route("get", "/stats/outcomes", ({ url }) =>
    HttpResponse.json(seed.overviewByRange[url.searchParams.get("range") ?? "today"]!.outcomes),
  ),
  route("get", "/aiops/health", () => HttpResponse.json(seed.aiHealth)),

  // ---- Inbox -------------------------------------------------------------
  route("get", "/topics", () =>
    HttpResponse.json(Object.keys(seed.topicCounts).filter((name) => name !== "All")),
  ),
  route("get", "/messages/topic-counts", ({ url }) => {
    if (scenario() === "empty") return HttpResponse.json({ All: 0 });
    const q = url.searchParams.get("q")?.toLowerCase();
    const needsYou = url.searchParams.get("needs_you") === "true";
    if (!needsYou && !q) return HttpResponse.json(seed.topicCounts);
    const counts: Record<string, number> = { All: 0 };
    for (const message of db.messages) {
      if (needsYou && message.classification?.action_level !== "action_needed") continue;
      if (
        q &&
        ![message.from_name, message.from_email, message.subject].some((text) =>
          text.toLowerCase().includes(q),
        )
      )
        continue;
      counts.All = (counts.All ?? 0) + 1;
      if (message.topic) counts[message.topic] = (counts[message.topic] ?? 0) + 1;
    }
    return HttpResponse.json(counts);
  }),
  route("get", "/messages", ({ url }) => {
    const topic = url.searchParams.get("topic");
    const q = url.searchParams.get("q")?.toLowerCase();
    const needsYou = url.searchParams.get("needs_you") === "true";
    const matches = db.messages.filter(
      (message) =>
        (!topic || message.topic === topic) &&
        (!needsYou || message.classification?.action_level === "action_needed") &&
        (!q ||
          [message.from_name, message.from_email, message.subject].some((text) =>
            text.toLowerCase().includes(q),
          )),
    );
    return page(matches, url);
  }),
  route("get", "/ai-ops", () =>
    HttpResponse.json(
      scenario() === "empty"
        ? { ...seed.aiOps, pii_redacted_24h: 0, pii_by_class_24h: {} }
        : scenario() === "no-live"
          ? {
              ...seed.aiOps,
              recent_calls: seed.aiOps.recent_calls.filter((call) => call.prompt !== "classify"),
            }
          : seed.aiOps,
    ),
  ),
  route("get", "/ai-health/evals", ({ url }) => {
    const limit = Number(url.searchParams.get("limit") ?? 20);
    const runs =
      scenario() === "empty"
        ? []
        : scenario() === "one-run"
          ? seed.evalRuns.slice(0, 1)
          : scenario() === "evals-newest-no-split"
            ? seed.evalRuns.map((run, index) => (index === 0 ? withoutSplits(run) : run))
            : scenario() === "evals-no-split"
              ? seed.evalRuns.map(withoutSplits)
              : seed.evalRuns;
    return HttpResponse.json({ runs: runs.slice(0, limit) });
  }),
  route("get", "/messages/digest", () => {
    const today = db.messages.map((message) => message.classification?.action_level);
    const count = (level: string) => today.filter((value) => value === level).length;
    return HttpResponse.json({
      needs_you: count("action_needed"),
      info_only: count("info_only"),
      promotional: count("promotional"),
      unsorted: 0,
    });
  }),
  route("get", "/messages/:id", ({ params }) => {
    const message = db.messages.find((candidate) => candidate.id === params.id);
    if (!message) return notFound();
    if (scenario() === "customer-down" && message.customer) {
      // The customer's system cannot be reached: say so, and show nothing from an earlier look.
      const down = {
        id: null,
        display: "Customer system unavailable",
        match_method: message.customer.match_method,
        owner_verified: false,
        summary: "",
        refund: null,
      };
      return HttpResponse.json({ ...message, customer: down });
    }
    if (scenario() === "raw-order-id" && message.classification) {
      const id = "ZR-2026-001678";
      return HttpResponse.json({
        ...message,
        subject: `Where is order ${id}?`,
        body_text: `Hello, please check order ${id} for me.`,
        classification: { ...message.classification, entities: [{ type: "order", value: id }] },
      });
    }
    return HttpResponse.json(message);
  }),
  route("get", "/messages/:id/draft", ({ params }) => {
    if (!db.messages.some((candidate) => candidate.id === params.id)) return notFound();
    const draft = seed.drafts[String(params.id)] ?? seed.noDraft;
    if (scenario() !== "customer-down" || draft.state !== "draft") return HttpResponse.json(draft);
    // The customer's system cannot be reached: no body and no values, nothing from an earlier look.
    const facts = draft.facts.map((fact) => ({ ...fact, value: null }));
    return HttpResponse.json({ ...draft, unavailable: true, body: null, facts, checks: [] });
  }),
  route("get", "/attachments/:id/url", () =>
    HttpResponse.json({
      url: "data:text/plain,Sample%20attachment",
      expires_at: new Date(Date.now() + 60000).toISOString(),
    }),
  ),
  route("post", "/messages/:id/corrections", async ({ params, body }) => {
    const message = db.messages.find((candidate) => candidate.id === params.id);
    if (!message) return notFound();
    const correction = await body<Schemas["CorrectionRequest"]>();
    if (correction.field === "topic") {
      message.topic = correction.new_value;
      if (message.classification) {
        message.classification.topic = correction.new_value;
        message.classification.corrected = true;
      }
    }
    return done();
  }),
  route("post", "/messages/:id/escalate", async ({ params, body }) => {
    const message = db.messages.find((candidate) => candidate.id === params.id);
    if (!message) return notFound();
    const { reason } = await body<Schemas["ReasonRequest"]>();
    message.status = "with_person";
    db.reviews.push({
      ...seed.seedReviews()[0]!,
      id: newId("r"),
      customer_name: message.from_name,
      subject: message.subject,
      reason_code: "sent_by_person",
      reason_text: `Sent by a person: ${reason}`,
      age_s: 60,
      facts: [],
      documents: [],
      message: { from_email: message.from_email, body_text: message.body_text },
      draft: { body: message.reply?.body ?? "", state: "draft", unavailable: false },
    });
    return done();
  }),

  // ---- Needs approval ----------------------------------------------------
  route("get", "/review-items/count", () =>
    HttpResponse.json({ pending: scenario() === "empty" ? 0 : pendingReviews().length }),
  ),
  route("get", "/review-items", ({ url }) =>
    scenario() === "review-list-error"
      ? problem(501, "not_implemented", "Not built yet.")
      : page(
          pendingReviews()
            .sort((a, b) => b.age_s - a.age_s)
            .map(reviewSummary),
          url,
        ),
  ),
  route("get", "/review-items/:id", ({ params }) => {
    const item = db.reviews.find((candidate) => candidate.id === params.id);
    return item ? HttpResponse.json(item) : notFound();
  }),
  route("post", "/review-items/:id/approve", async ({ params, body }) => {
    const request = await body<Schemas["ApproveRequest"]>();
    const { item, failure } = decide(params.id!, request.version);
    if (!item) return failure!;
    if (request.body) {
      const unmatched = unmatchedFacts(request.body, [
        item.draft.body ?? "",
        item.message.body_text,
        ...item.facts.map((f) => f.value ?? ""),
      ]);
      if (unmatched.length) {
        return problem(
          422,
          "grounding_failed",
          "Some facts are not in the customer record or approved documents.",
          unmatched,
        );
      }
    }
    item.status = "done";
    return done();
  }),
  route("post", "/review-items/:id/reject", async ({ params, body }) => {
    const { item, failure } = decide(params.id!, (await body<Schemas["RejectRequest"]>()).version);
    if (!item) return failure!;
    item.status = "done";
    return done();
  }),
  route("post", "/review-items/:id/assign", async ({ params, body }) => {
    const { item, failure } = decide(params.id!, (await body<Schemas["AssignRequest"]>()).version);
    if (!item) return failure!;
    item.version += 1;
    return done();
  }),

  // ---- Spam --------------------------------------------------------------
  route("get", "/spam/stats", () =>
    HttpResponse.json(
      scenario() === "empty"
        ? { stopped_today: 0, released_7d: 0, viruses_today: 0 }
        : { stopped_today: 242, released_7d: db.released, viruses_today: 4 },
    ),
  ),
  route("get", "/spam", ({ url }) => {
    const reason = url.searchParams.get("reason");
    return page(
      db.spam.filter((item) => !reason || item.reason === reason),
      url,
    );
  }),
  route("post", "/spam/:id/release", ({ params }) => {
    const item = db.spam.find((candidate) => candidate.id === params.id);
    if (!item) return notFound();
    if (item.reason === "virus")
      return problem(409, "virus", "Mail with a virus can never be released.");
    db.spam = db.spam.filter((candidate) => candidate !== item);
    db.released += 1;
    return done();
  }),
  route("post", "/spam/:id/block-sender", ({ params }) => {
    db.spam = db.spam.filter((candidate) => candidate.id !== params.id);
    return done();
  }),

  // ---- Chats -------------------------------------------------------------
  route("get", "/conversations/stats", () =>
    HttpResponse.json(
      scenario() === "empty"
        ? { live: 0, waiting_person: 0 }
        : {
            live: 38,
            waiting_person: db.chats.filter((chat) => chat.status === "waiting_person").length,
          },
    ),
  ),
  route("get", "/conversations", ({ url }) => page(db.chats.map(summaryOfChat), url)),
  route("get", "/conversations/:id", ({ params }) => {
    const chat = db.chats.find((candidate) => candidate.id === params.id);
    return chat ? HttpResponse.json(chat) : notFound();
  }),
  route("post", "/conversations/:id/takeover", ({ params, user }) => {
    const chat = db.chats.find((candidate) => candidate.id === params.id);
    if (!chat) return notFound();
    if (scenario() === "conflict" || (chat.assigned_agent && chat.assigned_agent !== user.name)) {
      return problem(409, "already_handled", "Already handled by Rahul Verma.");
    }
    chat.assigned_agent = user.name;
    chat.status = "agent";
    return done();
  }),
  route("post", "/conversations/:id/messages", async ({ params, body, user }) => {
    const chat = db.chats.find((candidate) => candidate.id === params.id);
    if (!chat || chat.assigned_agent !== user.name)
      return problem(409, "not_taken_over", "Take over the chat first.");
    const { text } = await body<Schemas["ChatReplyRequest"]>();
    const sent_at = new Date().toISOString();
    chat.messages.push({
      id: newId("m"),
      role: "agent",
      author: user.name,
      text,
      sources: [],
      at: sent_at,
    });
    chat.last_text = text;
    chat.last_at = sent_at;
    return done();
  }),
  route("post", "/conversations/:id/release", ({ params }) => {
    const chat = db.chats.find((candidate) => candidate.id === params.id);
    if (!chat) return notFound();
    chat.assigned_agent = null;
    chat.status = "ai";
    return done();
  }),
  route("post", "/conversations/:id/resolve", ({ params }) => {
    const chat = db.chats.find((candidate) => candidate.id === params.id);
    if (!chat) return notFound();
    chat.assigned_agent = null;
    chat.status = "resolved";
    return done();
  }),

  // ---- Audit -------------------------------------------------------------
  route("get", "/audit-events/export.csv", ({ url }) => {
    const rows = filterAudit(url).map((e) => [
      e.id,
      e.at,
      e.at,
      e.channel,
      e.customer,
      e.topic,
      e.result,
      "system",
      "",
      "inbound_message",
      "",
      e.trace_id,
      "",
      "",
    ]);
    const header = [
      "event_id",
      "time_utc",
      "time_ist",
      "channel",
      "customer_ref",
      "topic",
      "result",
      "actor_kind",
      "actor_id",
      "subject_type",
      "subject_id",
      "trace_id",
      "manifest_id",
      "policy_version",
    ];
    const csv = [header, ...rows]
      .map((row) => row.map((cell) => `"${cell.replaceAll('"', '""')}"`).join(","))
      .join("\n");
    return new HttpResponse(csv, { headers: { "Content-Type": "text/csv" } });
  }),
  route("get", "/audit-events", ({ url }) => page(filterAudit(url), url)),
  route("get", "/traces/:id", ({ params }) => {
    const found = seed.traces.find((trace) => trace.trace_id === params.id);
    if (found) return HttpResponse.json(found);
    // Every message and chat has a trace; make a short one for those without sample steps.
    const message = db.messages.find((candidate) => candidate.trace_id === params.id);
    const chat = db.chats.find((candidate) => candidate.trace_id === params.id);
    const review = db.reviews.find((candidate) => candidate.trace_id === params.id);
    const spam = db.spam.find((candidate) => candidate.trace_id === params.id);
    const stopped = review ?? spam;
    if (stopped) {
      return HttpResponse.json({
        ...seed.traces[0]!,
        trace_id: params.id,
        customer: review?.customer_name ?? spam!.from_email,
        topic: review ? "Needs approval" : "Spam",
        total_ms: 300,
        steps: [
          { status: "info", name: "Received", detail: "stored encrypted", offset_ms: 0 },
          {
            status: "blocked",
            name: review ? "Stopped for a person" : "Stopped before the AI",
            detail: review?.reason_text ?? spam!.reason,
            offset_ms: 300,
          },
        ],
      });
    }
    if (!message && !chat) return notFound();
    return HttpResponse.json({
      ...seed.traces[0]!,
      trace_id: params.id,
      customer: message?.from_name ?? chat!.customer_name,
      topic: message?.topic ?? "Chat",
      started_at: message?.received_at ?? chat!.last_at,
      total_ms: 600,
      steps: [
        { status: "info", name: "Received", detail: "stored encrypted", offset_ms: 0 },
        {
          status: "ai",
          name: "Understood",
          detail: message?.classification?.intent ?? "chat question",
          offset_ms: 600,
        },
      ],
    });
  }),

  // ---- Knowledge ---------------------------------------------------------
  route("get", "/kb/documents", ({ url }) => page(documents(), url)),
  route("post", "/kb/documents/link", async ({ body, user }) => {
    const { url } = await body<Schemas["AddLinkRequest"]>();
    return addDocument(url.replace(/^https?:\/\//, ""), "Web page", user.name);
  }),
  http.post("*/api/v1/kb/documents", async ({ request }) => {
    const file = (await request.formData()).get("file");
    const user = currentUser();
    if (!user) return problem(401, "not_signed_in", "Please sign in.");
    if (!(file instanceof File)) return problem(422, "no_file", "Choose a file first.");
    const extension = file.name.split(".").pop()?.toUpperCase() ?? "File";
    return addDocument(file.name.replace(/\.[^.]+$/, ""), extension, user.name);
  }),
  route("post", "/kb/documents/:id/approve", ({ params }) => {
    const document = db.documents.find((candidate) => candidate.id === params.id);
    if (!document) return notFound();
    for (const other of db.documents) {
      if (other.name === document.name && other.status === "approved") {
        other.status = "retired";
        other.note = `replaced by ${document.version}`;
      }
    }
    document.status = "approved";
    return done();
  }),
  route("post", "/kb/documents/:id/retire", ({ params }) => {
    const document = db.documents.find((candidate) => candidate.id === params.id);
    if (!document) return notFound();
    document.status = "retired";
    return done();
  }),
  route("post", "/kb/test-query", async ({ body }) => {
    const { question } = await body<Schemas["TestQueryRequest"]>();
    const hit = KB_ANSWERS.find((candidate) => candidate.match.test(question));
    // Only approved documents can answer.
    const document = hit && db.documents.find((d) => d.name === hit.doc && d.status === "approved");
    if (!hit || !document) return HttpResponse.json({ answer: null, sources: [] });
    return HttpResponse.json({
      answer: hit.answer,
      sources: [
        { doc: document.name, version: document.version, section: hit.section, score: hit.score },
      ],
    });
  }),

  // ---- Connectors --------------------------------------------------------
  route("get", "/connectors/catalog", ({ url }) => {
    url.searchParams.set("limit", "100");
    return HttpResponse.json({ items: seed.catalog, next_cursor: null });
  }),
  route("get", "/channel-accounts", ({ url }) => page(db.accounts, url)),
  route("get", "/customer-sources", ({ url }) => page(db.sources, url)),
  route("post", "/channel-accounts", async ({ body }) => {
    const { type, config } = await body<Schemas["NewChannelAccount"]>();
    const account: Schemas["ChannelAccount"] = {
      id: newId("ca"),
      type,
      display: seed.catalog.find((c) => c.type === type)?.name ?? type,
      status: "connected",
      detail: config.host ?? config.address ?? "Connected just now",
      last_sync_at: null,
    };
    db.accounts.push(account);
    return HttpResponse.json(account);
  }),
  route("post", "/channel-accounts/:id/test", () =>
    HttpResponse.json({ ok: true, detail: "Connection works." }),
  ),
  route("post", "/channel-accounts/:id/api-key", () =>
    HttpResponse.json({ api_key: "zx_test_sample_key_shown_once" }),
  ),
  route("delete", "/channel-accounts/:id", ({ params }) => {
    db.accounts = db.accounts.filter((account) => account.id !== params.id);
    return done();
  }),
  route("post", "/customer-sources/test", async ({ body }) => {
    const { config } = await body<Schemas["NewCustomerSource"]>();
    // A user that can write must be rejected.
    if (config.user === "admin" || config.user === "root") {
      return HttpResponse.json({
        ok: false,
        detail: "This user can write to your database. Please give a read-only user.",
      });
    }
    return HttpResponse.json({
      ok: true,
      detail: "Connected. A test write was refused, so the user is read-only.",
    });
  }),
  route("post", "/customer-sources/:id/test", ({ params }) => {
    const source = db.sources.find((candidate) => candidate.id === params.id);
    if (!source) return notFound();
    // A source that was never tested fails once; testing again passes.
    const fails = source.status === "pending";
    source.status = fails ? "failing" : "connected";
    if (!fails && source.customer_count === null) source.customer_count = 1200;
    const checks: Schemas["SourceTestResult"]["checks"] = [
      { name: "connect", passed: true },
      { name: "read_only", passed: !fails },
      { name: "sample_lookup", passed: !fails },
    ];
    return HttpResponse.json({
      ok: !fails,
      checks,
      customer_count: fails ? null : source.customer_count,
      status: fails ? "failed" : "active",
    });
  }),
  route("post", "/customer-sources", async ({ body }) => {
    const { type } = await body<Schemas["NewCustomerSource"]>();
    const source: Schemas["CustomerSource"] = {
      id: newId("cs"),
      type,
      display: seed.catalog.find((c) => c.type === type)?.name ?? type,
      status: "connected",
      detail: "Connected just now",
      customer_count: null,
      last_sync_at: null,
    };
    db.sources.push(source);
    return HttpResponse.json(source);
  }),
  route("delete", "/customer-sources/:id", ({ params }) => {
    db.sources = db.sources.filter((source) => source.id !== params.id);
    return done();
  }),

  // ---- Settings ----------------------------------------------------------
  route("get", "/settings/kill-switch", () => {
    killSwitchReads += 1;
    const failing =
      scenario() === "kill-switch-error" ||
      (scenario() === "kill-switch-flaky" && killSwitchReads === 1);
    return failing
      ? problem(501, "not_implemented", "Not built yet.")
      : HttpResponse.json({ paused: db.killSwitch });
  }),
  route("put", "/settings/kill-switch", async ({ body }) => {
    db.killSwitch = (await body<Schemas["KillSwitch"]>()).paused;
    return HttpResponse.json({ paused: db.killSwitch });
  }),
  route("get", "/policies/current", () => HttpResponse.json(db.policy)),
  route("post", "/policies/proposals", async ({ body, user }) => {
    const { topics } = await body<Schemas["NewPolicyProposal"]>();
    const risky = isRisky(db.policy.topics, topics);
    if (risky) {
      db.policy.pending = {
        id: newId("p"),
        proposed_by: user.name,
        proposed_by_id: user.id,
        created_on: new Date().toISOString().slice(0, 10),
        topics,
      };
    } else {
      db.policy = { version: db.policy.version + 1, topics, pending: null };
    }
    return HttpResponse.json({ version: db.policy.version, needs_second_approval: risky });
  }),
  route("post", "/policies/proposals/:id/approve", ({ user }) => {
    const pending = db.policy.pending;
    if (!pending) return notFound();
    if (pending.proposed_by_id === user.id) {
      return problem(403, "needs_second_approval", "A different admin must approve this change.");
    }
    db.policy = { version: db.policy.version + 1, topics: pending.topics, pending: null };
    return done();
  }),
  route("get", "/users", ({ url }) => page(db.users, url)),
  route("post", "/users/invite", async ({ body }) => {
    const invite = await body<Schemas["InviteRequest"]>();
    if (db.users.some((user) => user.email.toLowerCase() === invite.email.toLowerCase())) {
      return problem(409, "email_taken", "That address cannot be invited.");
    }
    const user = { id: newId("u"), ...invite };
    db.users.push(user);
    const result: Schemas["InviteResult"] = {
      user,
      invite_link: "https://app.example.test/accept-invite?token=mock",
      expires_at: new Date(Date.now() + 7 * 24 * 3600 * 1000).toISOString(),
    };
    return HttpResponse.json(result, { status: 201 });
  }),
  route("patch", "/users/:id", async ({ params, body }) => {
    const user = db.users.find((candidate) => candidate.id === params.id);
    if (!user) return notFound();
    const { role } = await body<Schemas["UserPatch"]>();
    if (user.role === "admin" && role !== "admin" && onlyAdmin(user.id)) {
      return problem(409, "last_admin", "There must always be one admin.");
    }
    user.role = role;
    return HttpResponse.json(user);
  }),
  route("delete", "/users/:id", ({ params }) => {
    const user = db.users.find((candidate) => candidate.id === params.id);
    if (!user) return notFound();
    if (user.role === "admin" && onlyAdmin(user.id)) {
      return problem(409, "last_admin", "There must always be one admin.");
    }
    db.users = db.users.filter((candidate) => candidate.id !== params.id);
    return done();
  }),
  route("get", "/settings/data", () => HttpResponse.json(db.data)),
  route("put", "/settings/data", async ({ body }) => {
    const next = await body<Schemas["DataSettingsPatch"]>();
    const whole = (n: unknown, low: number, high: number) =>
      Number.isInteger(n) && (n as number) >= low && (n as number) <= high;
    if (!whole(next.retention_days, 7, 90) || !whole(next.max_auto_replies_per_hour, 0, 2000)) {
      return problem(422, "validation_error", "Keep 7 to 90 days and 0 to 2000 replies per hour.");
    }
    // Region and key alias are read-only: only the two numbers change.
    db.data.retention_days = next.retention_days;
    db.data.max_auto_replies_per_hour = next.max_auto_replies_per_hour;
    return HttpResponse.json(db.data);
  }),
];
