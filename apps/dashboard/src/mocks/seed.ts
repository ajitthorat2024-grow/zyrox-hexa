/** Fake sample data, copied from design/screens. Never put real customer data here. */

import type { Schemas } from "@/api/client";

const IST_OFFSET = "+05:30";
const today = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(new Date());

/** An ISO time today, given as IST "HH:mm" or "HH:mm:ss". */
export const at = (clock: string) =>
  new Date(`${today}T${clock.length === 5 ? `${clock}:00` : clock}${IST_OFFSET}`).toISOString();

const rupees = (amount: string) => ({ amount, currency: "INR" });

export const users: Schemas["User"][] = [
  { id: "u1", name: "Neha Sharma", email: "neha@acme-retail.example", role: "admin" },
  { id: "u2", name: "Rahul Verma", email: "rahul@acme-retail.example", role: "agent" },
  { id: "u3", name: "Priya Kulkarni", email: "priya@acme-retail.example", role: "reviewer" },
  { id: "u4", name: "Amit Desai", email: "amit@acme-retail.example", role: "supervisor" },
];

export const tenant = { id: "t1", name: "Acme Retail" };

type MessageSeed = [
  id: string,
  name: string,
  email: string,
  time: string,
  subject: string,
  topic: string,
  intent: string,
  status: Schemas["MessageSummary"]["status"],
  body: string,
  entities: [string, string][],
  confidence: number,
  customer: string,
  customerSummary: string,
  reply: string,
  trace: string,
];

const messageSeeds: MessageSeed[] = [
  [
    "e1",
    "Rahul Mehta",
    "rahul.m@mail.example.test",
    "14:32",
    "When will my refund arrive?",
    "Refund",
    "refund status",
    "waiting_approval",
    "Hi, I returned the blender from order #4471 last week. When will I get my money back?",
    [["order", "#4471"]],
    0.97,
    "Matched by email",
    "6 past orders",
    "Hi Rahul, your refund of ₹2,499 for order #4471 was issued on 28 Nov.\nIt should reach your account by 3 Dec.",
    "tr_8f21c4",
  ],
  [
    "e2",
    "Priya Iyer",
    "priya.iyer@post.example.test",
    "14:28",
    "Where is my order? It said 2 days",
    "Order status",
    "delivery tracking",
    "waiting_approval",
    "My order #4502 was supposed to come yesterday. Can you check?",
    [["order", "#4502"]],
    0.95,
    "Matched by email",
    "2 past orders",
    "Hi Priya, order #4502 left our Pune warehouse on 30 Nov with BlueDart (AWB 7781 2290).\nIt is out for delivery today.",
    "tr_8f2111",
  ],
  [
    "e3",
    "Vikram Rao",
    "vikram.rao@inbox.example.test",
    "14:21",
    "Refund for TV order #8812",
    "Refund",
    "refund request",
    "waiting_approval",
    "The TV arrived with a cracked screen. Photos attached. I want a full refund of ₹42,990.",
    [
      ["order", "#8812"],
      ["amount", "₹42,990"],
      ["file", "invoice.pdf"],
    ],
    0.93,
    "Matched by order ID",
    "1 past order",
    "Hi Vikram, we are sorry the TV arrived damaged. We have started a full refund of ₹42,990 for order #8812.\nPickup is booked for 3 Dec.",
    "tr_8f2112",
  ],
  [
    "e4",
    "Gopal Shetty",
    "accounts@trader.example.test",
    "14:09",
    "GST invoice needed for November orders",
    "Billing",
    "invoice copy",
    "with_person",
    "Please send GST invoices for all our November orders.",
    [
      ["month", "Nov 2026"],
      ["GSTIN", "found"],
    ],
    0.91,
    "Matched by email",
    "business account",
    "Hi Gopal, the 4 GST invoices for November are attached.\nYour GSTIN 27AAB…1Z5 is on each one.",
    "tr_8f20de",
  ],
  [
    "e5",
    "Aisha Khan",
    "aisha.k@mail.example.test",
    "13:57",
    "Third time asking, I want to talk to your lawyer",
    "Complaint",
    "escalation",
    "with_person",
    "This is the third time I am writing. Nobody fixes my account. I will take legal action.",
    [
      ["words", "legal action"],
      ["tone", "angry"],
    ],
    0.88,
    "Matched by email",
    "3 open tickets",
    "MailDesk AI sent a short holding note and moved this to the Complaints team with high priority.",
    "tr_8f2177",
  ],
  [
    "e6",
    "Meera Joshi",
    "meera.j@mail.example.test",
    "13:40",
    "Does the 1.5 ton AC come with installation?",
    "Product question",
    "product info",
    "auto_replied",
    "Is installation free for the 1.5 ton split AC? I am in Nashik.",
    [
      ["product", "1.5T split AC"],
      ["city", "Nashik"],
    ],
    0.94,
    "New customer",
    "added today",
    "Hi Meera, yes. Standard installation is free in Nashik, and our technician visits within 48 hours of delivery.\nSource: Installation policy v3.",
    "tr_8f2113",
  ],
  [
    "e7",
    "Deepak Nair",
    "deepak.nair@mail.example.test",
    "13:22",
    "Parcel shows delivered but I did not get it",
    "Delivery issue",
    "missing parcel",
    "waiting_approval",
    "Tracking for #4390 says delivered yesterday but nothing came. Please help.",
    [["order", "#4390"]],
    0.72,
    "Matched by email",
    "9 past orders",
    "Hi Deepak, sorry about this. We have raised a trace with the courier for #4390 and will update you within 24 hours.",
    "tr_8f2114",
  ],
];

/** The customer panel of a mail, as the API returns it. Invented people only. */
function customerFor(id: string, name: string, summary: string): Schemas["CustomerMatch"] {
  if (id === "e1") {
    return {
      id: "C-4471",
      display: name,
      match_method: "email",
      owner_verified: true,
      summary: "Refund RF-4471 is issued: INR 2499.00",
      refund: {
        refund_id: "RF-4471",
        amount: "2499.00",
        currency: "INR",
        status: "issued",
        expected_by: "2026-12-03T00:00:00Z",
      },
    };
  }
  if (id === "e3") {
    return {
      id: null,
      display: "Possible match, not verified",
      match_method: "order_id",
      owner_verified: false,
      summary: "",
      refund: null,
    };
  }
  if (id === "e6") {
    return {
      id: null,
      display: "No match",
      match_method: "none",
      owner_verified: false,
      summary: "",
      refund: null,
    };
  }
  return {
    id: `C-${id}`,
    display: name,
    match_method: "email",
    owner_verified: true,
    summary,
    refund: null,
  };
}

export function seedMessages(): Schemas["MessageDetail"][] {
  return messageSeeds.map(
    ([
      id,
      from_name,
      from_email,
      time,
      subject,
      topic,
      intent,
      status,
      body_text,
      entities,
      confidence,
      ,
      summary,
      reply,
      trace_id,
    ]) => ({
      id,
      from_name,
      from_email,
      subject,
      received_at: at(time),
      topic,
      status,
      has_attachments: id === "e3",
      ai_state: "done",
      body_text,
      mailbox_type: "company",
      attachments:
        id === "e3"
          ? [{ id: "f1", name: "invoice.pdf", mime: "application/pdf", scan: "clean" }]
          : [],
      classification: {
        topic,
        intent,
        entities: entities.map(([type, value]) => ({ type, value })),
        confidence,
        method: "llm",
        needs_person: false,
        corrected: false,
        action_level: id === "e7" ? "action_needed" : "info_only",
        agreement: 3,
        runs: 3,
        reason: "Asks where a refund is",
      },
      assist:
        id === "e7"
          ? {
              summary: "The parcel shows as delivered but never arrived. The sender asks for help.",
              why_it_matters: "Ignoring it may mean the parcel is lost for good.",
              due_date: null,
              draft_reply:
                "Hi Deepak, thank you for telling us. We are checking with the courier. Regards",
              draft_only: true,
            }
          : null,
      customer: customerFor(id, from_name, summary),
      reply: {
        state:
          status === "auto_replied" ? "sent" : status === "waiting_approval" ? "draft" : "none",
        body: reply,
        sent_at: status === "auto_replied" ? at(`${time}:41`) : null,
      },
      trace_id,
    }),
  );
}

type Draft = Schemas["MessageDraft"];

const draftBase: Draft = {
  state: "draft",
  draft_only: true,
  review_status: "pending",
  mode: "draft",
  reason_code: "within_policy",
  reason_text: "Within the rules, so a draft was written from the customer's record.",
  confidence: 0.93,
  intent: "REFUND_STATUS",
  topic: "Refunds",
  policy_version: 1,
  template_id: "refund_approved",
  template_version: 1,
  unavailable: false,
  body: null,
  facts: [],
  checks: [
    { gate: "G6a", name: "ownership", passed: true },
    { gate: "G7", name: "policy", passed: true },
    { gate: "lint", name: "template", passed: true },
    { gate: "G6b", name: "grounding (checked again now)", passed: true },
  ],
  trace_id: "tr_8f21c4",
};

/** What the draft panel shows when no draft was written for the email. */
export const noDraft: Draft = {
  ...draftBase,
  state: "none",
  review_status: null,
  mode: null,
  reason_code: null,
  reason_text: "No draft was written for this message.",
  confidence: null,
  intent: null,
  topic: null,
  policy_version: null,
  template_id: null,
  template_version: null,
  checks: [],
  trace_id: null,
};

/** Invented drafts, keyed by message id: a refund draft, a delivery draft, one for a person. */
export const drafts: Record<string, Draft> = {
  e1: {
    ...draftBase,
    body: "Hello Rahul Mehta,\n\nThank you for your message. Your refund RF-4471 for ₹2,499.00 is approved.\n\nKind regards,\nSupport team",
    facts: [
      { label: "Customer name", value: "Rahul Mehta", source: "customers C4471 · name" },
      { label: "Refund number", value: "RF-4471", source: "refunds RF-4471 · refund_id" },
      { label: "Refund amount", value: "₹2,499.00", source: "refunds RF-4471 · amount" },
    ],
  },
  e2: {
    ...draftBase,
    intent: "ORDER_STATUS",
    topic: "Order status",
    template_id: "delivery_status",
    confidence: 0.95,
    trace_id: "tr_8f2111",
    body: "Hello Priya Iyer,\n\nThank you for your message. The status of your order ZR-4502 is shipped.\n\nKind regards,\nSupport team",
    facts: [
      { label: "Customer name", value: "Priya Iyer", source: "customers C4502 · name" },
      { label: "Order number", value: "ZR-4502", source: "orders ZR-4502 · order_id" },
      { label: "Order status", value: "shipped", source: "orders ZR-4502 · status" },
    ],
  },
  e4: {
    ...draftBase,
    state: "person",
    mode: "person",
    reason_code: "refund_overdue",
    reason_text: "The refund date has passed, so a person checks it.",
    confidence: 0.9,
    policy_version: null,
    template_id: null,
    template_version: null,
    checks: [],
    trace_id: "tr_8f2113",
  },
};

export const topicCounts: Record<string, number> = {
  All: 5124,
  Refund: 1210,
  "Order status": 1640,
  "Delivery issue": 620,
  Billing: 380,
  Complaint: 210,
  "Product question": 540,
};

export type ReviewSeed = Schemas["ReviewItemDetail"] & { status: "pending" | "done" };

const checks = [
  { gate: "G6a", name: "Sender owns this record", passed: true },
  { gate: "G6b", name: "Every number matches the record", passed: true },
  { gate: "G6", name: "Personal data masked for the AI", passed: true },
  { gate: "G7", name: "Tone check passed", passed: true },
];

function review(
  id: string,
  customer_name: string,
  email: string,
  channel: Schemas["ReviewItem"]["channel"],
  minutes: number,
  reason_code: string,
  reason_text: string,
  subject: string,
  body: string,
  draft: string,
  facts: string[],
  documents: [string, string, string][],
): ReviewSeed {
  return {
    id,
    customer_name,
    channel,
    subject,
    reason_code,
    reason_text,
    age_s: minutes * 60,
    version: 1,
    status: "pending",
    confidence: Number(/0\.\d+/.exec(reason_text)?.[0] ?? 0.9),
    trace_id: `tr_review_${id}`,
    message: { from_email: email, body_text: body },
    draft: { body: draft, state: "draft", unavailable: false },
    facts: facts.map((value) => ({ label: "Record", value, source: "customer database" })),
    documents: documents.map(([doc, version, section]) => ({ doc, version, section })),
    checks,
  };
}

export function seedReviews(): ReviewSeed[] {
  const designed = [
    review(
      "r1",
      "Vikram Rao",
      "vikram.rao@inbox.example.test",
      "email",
      42,
      "amount_over_limit",
      "Refund above ₹4,999",
      "Refund for TV order #8812",
      "The TV arrived with a cracked screen. Photos attached. I want a full refund of ₹42,990.",
      "Hi Vikram,\nWe are sorry the TV arrived damaged. We have started a full refund of ₹42,990 for order #8812, and a pickup is booked for 3 Dec between 10 am and 2 pm.\nThe money will reach your original payment method within 5 to 7 working days after pickup.\nTeam Acme Retail",
      [
        'Order #8812 · Sony 55" TV · ₹42,990',
        "Delivered 29 Nov · damage photos in invoice.pdf",
        "Paid by UPI · no earlier refunds",
      ],
      [
        ["Refund policy", "v4", "section 2.1 (damaged items)"],
        ["Pickup policy", "v2", ""],
      ],
    ),
    review(
      "r2",
      "Aisha Khan",
      "aisha.k@mail.example.test",
      "email",
      35,
      "legal_words",
      "Legal words",
      "Third time asking, I want to talk to your lawyer about this",
      "This is the third time I am writing. Nobody fixes my account. I will take legal action.",
      "Hi Aisha,\nI am sorry we have let you down three times. A senior member of our team now owns your case and will call you today before 6 pm.\nTeam Acme Retail",
      [
        "3 open tickets since 12 Nov",
        "Account locked after password resets",
        "Priority customer since 2023",
      ],
      [["Complaint handling guide", "v1", ""]],
    ),
    review(
      "r3",
      "Sofia Lobo",
      "sofia.lobo@mail.example.test",
      "chat",
      18,
      "low_confidence",
      "Low confidence 0.61",
      "Can I change the delivery address after dispatch?",
      "I ordered a sofa but I am moving next week. Can you send it to my new address in Bandra?",
      "Hi Sofia,\nYes, we can change the address once before delivery. Please share the full new address and pincode, and we will confirm the new delivery date.\nTeam Acme Retail",
      ["Order #4610 · 3-seater sofa", "Dispatched 30 Nov · not out for delivery yet"],
      [["Delivery FAQ", "v5", "address change"]],
    ),
    review(
      "r4",
      "Deepak Nair",
      "deepak.nair@mail.example.test",
      "email",
      12,
      "missing_parcel",
      "Missing parcel",
      "Parcel shows delivered but I did not get it",
      "Tracking for #4390 says delivered yesterday but nothing came. Please help.",
      "Hi Deepak,\nSorry about this. We have raised a trace with the courier for order #4390 and will update you within 24 hours. If it is not found, we will send a replacement free of cost.\nTeam Acme Retail",
      ["Order #4390 · marked delivered 30 Nov 18:40", "No delivery photo from courier"],
      [["Lost parcel policy", "v2", ""]],
    ),
    review(
      "r5",
      "Kenji Tanaka",
      "kenji.t@secure.example.test",
      "email",
      6,
      "new_sender",
      "New sender, no record",
      "Bulk order for 40 office chairs",
      "We want 40 ergonomic chairs for our Pune office. Do you offer business pricing?",
      "Hi Kenji,\nThank you for your interest. Our business team will send a quote for 40 chairs within one working day.\nTeam Acme Retail",
      ["No customer record found (new sender)"],
      [["Business orders guide", "v1", ""]],
    ),
  ];
  // The design shows 14 waiting; the rest are short, newer items.
  const names = [
    "Anita Pillai",
    "Karan Singh",
    "Divya Menon",
    "Imran Sheikh",
    "Lata Gokhale",
    "Suresh Babu",
    "Pooja Shah",
    "Nikhil Jain",
    "Farida Contractor",
  ];
  const rest = names.map((name, index) => {
    const first = name.split(" ")[0] ?? name;
    const order = 4700 + index;
    return review(
      `r${index + 6}`,
      name,
      `${first.toLowerCase()}@example.com`,
      "email",
      5 - Math.floor(index / 2),
      "low_confidence",
      `Low confidence 0.${70 + index}`,
      `Question about order #${order}`,
      `Can you check order #${order} for me?`,
      `Hi ${first},\nWe are checking order #${order} and will reply today.\nTeam Acme Retail`,
      [`Order #${order}`],
      [],
    );
  });
  // The last waiting item is one whose draft cannot be shown right now (the customer system could
  // not be reached), so the page's unavailable state can be seen without a scenario. It replaces
  // the 14th item, so the queue still has 14.
  const last = rest.pop()!;
  const unavailable: ReviewSeed = {
    ...last,
    id: "r-unavailable",
    customer_name: "Farida Contractor",
    trace_id: "tr_review_r-unavailable",
    confidence: null,
    draft: { body: null, state: "draft", unavailable: true },
    facts: [{ label: "Order", value: null, source: "orders #4708 · order_id" }],
    checks: [],
  };
  return [...designed, ...rest, unavailable];
}

export function seedSpam(): Schemas["SpamItem"][] {
  const rows: [string, string, string, Schemas["SpamItem"]["reason"], number | null][] = [
    ["s1", "win-prize@mail.example.test", "Congratulations! You won an iPhone 17", "spam", 14.2],
    [
      "s2",
      "security@secure.example.test",
      "Your account is blocked, verify KYC now",
      "phishing",
      18.9,
    ],
    [
      "s3",
      "mailer-daemon@mailer.example.test",
      "Delivery Status Notification (Failure)",
      "bounce",
      null,
    ],
    ["s4", "rohan.d@mail.example.test", "Out of office until 8 Dec", "auto_reply", null],
    ["s5", "news@shop.example.test", "Mega winter sale, 70% off everything", "newsletter", 6.1],
    ["s6", "anita.p@mail.example.test", "RE: invoice for order 4421 (see zip)", "virus", 9.8],
    ["s7", "karan.s@post.example.test", "Urgent: refund money not received!!!", "spam", 5.4],
  ];
  return rows.map(([id, from_email, subject, reason, score], index) => ({
    id,
    from_email,
    subject,
    reason,
    score,
    trace_id: `tr_spam_${id}`,
    received_at: at(`13:${50 - index}`),
  }));
}

type ChatLine = [role: "customer" | "ai", text: string, clock: string, source?: string];

function chat(
  id: string,
  name: string,
  email: string,
  status: Schemas["Conversation"]["status"],
  customer_since: string,
  orders: number,
  open_order: string | null,
  mood: string,
  lines: ChatLine[],
  trace_id: string,
): Schemas["ConversationDetail"] {
  const messages = lines.map(([role, text, clock, source], index) => ({
    id: `${id}-${index}`,
    role,
    author: role === "customer" ? name : "MailDesk AI",
    text,
    sources: source ? [source] : [],
    at: at(clock),
  }));
  const last = messages[messages.length - 1]!;
  return {
    id,
    customer_name: name,
    last_text: last.text,
    last_at: last.at,
    status,
    messages,
    customer: { email, customer_since, orders, open_order, mood },
    assigned_agent: null,
    trace_id,
  };
}

export function seedChats(): Schemas["ConversationDetail"][] {
  return [
    chat(
      "c1",
      "Kenji Tanaka",
      "kenji.t@secure.example.test",
      "ai",
      "Mar 2024",
      4,
      "#4588",
      "Calm",
      [
        ["customer", "Hi, where is my refund for the headphones?", "14:29:40"],
        [
          "ai",
          "Hi Kenji. Your refund of ₹3,299 for order #4588 was issued on 29 Nov. It should reach your ICICI card by 4 Dec.",
          "14:29:41",
          "From: refunds record #R-2291",
        ],
        ["customer", "Got it, thanks!", "14:30:02"],
      ],
      "tr_8f21a9",
    ),
    chat(
      "c2",
      "Sofia Lobo",
      "sofia.lobo@mail.example.test",
      "waiting_person",
      "Jan 2025",
      2,
      "#4610",
      "A bit worried",
      [
        ["customer", "I am moving next week. Can my sofa go to the new address?", "14:25:10"],
        [
          "ai",
          "Yes, you can change the address once before delivery. Your order #4610 has not left the hub yet. Please share the new address and pincode.",
          "14:25:12",
          "From: Delivery FAQ v5",
        ],
        ["customer", "Can I talk to a person please?", "14:27:03"],
        [
          "ai",
          "Of course. I am connecting you to our team now. A person will join in about 2 minutes.",
          "14:27:04",
        ],
      ],
      "tr_8f2121",
    ),
    chat(
      "c3",
      "Arjun Reddy",
      "arjun.r@mail.example.test",
      "ai",
      "New today",
      0,
      null,
      "Curious",
      [
        ["customer", "Is the Aero 2 backpack waterproof?", "14:11:20"],
        [
          "ai",
          "The Aero 2 is water resistant (IPX4), so it handles rain, but it should not go under water.",
          "14:11:21",
          "From: Product sheet Aero 2",
        ],
        ["customer", "Which colour is in stock?", "14:12:00"],
      ],
      "tr_8f2101",
    ),
    chat(
      "c4",
      "Nisha Bhat",
      "nisha.bhat@mail.example.test",
      "resolved",
      "Aug 2023",
      11,
      null,
      "Happy",
      [
        ["customer", "My coupon WINTER10 is not working.", "13:44:02"],
        [
          "ai",
          "Sorry about that. WINTER10 works on orders above ₹1,999. Your cart is ₹1,750 right now.",
          "13:44:03",
          "From: Offers page v12",
        ],
        ["customer", "Oh ok, thanks.", "13:48:10"],
      ],
      "tr_8f2122",
    ),
    chat(
      "c5",
      "Farhan Ali",
      "farhan.a@mail.example.test",
      "waiting_person",
      "Jun 2024",
      3,
      "#4633",
      "Annoyed",
      [
        ["customer", "The technician did not come. I need a person.", "13:35:00"],
        ["ai", "I am sorry. I am connecting you to our team now.", "13:35:02"],
      ],
      "tr_8f2123",
    ),
  ];
}

type StepSeed = [
  status: Schemas["TraceStep"]["status"],
  name: string,
  detail: string,
  offset: number,
];

function trace(
  trace_id: string,
  customer: string,
  topic: string,
  clock: string,
  total_ms: number,
  steps: StepSeed[],
): Schemas["Trace"] {
  return {
    trace_id,
    customer,
    topic,
    started_at: at(clock),
    total_ms,
    steps: steps.map(([status, name, detail, offset_ms]) => ({ status, name, detail, offset_ms })),
    model_version: "qwen-support v3.2",
    policy_version: "v18",
    manifest_id: "mf-0042",
    kms_key_alias: "acme-kms-07",
  };
}

export const traces: Schemas["Trace"][] = [
  trace("tr_8f21c4", "Rahul Mehta", "Refund", "14:32:06", 1900, [
    ["info", "Received", "Gmail push · stored encrypted", 0],
    ["ok", "Spam check passed", "score 0.4 · no auto-mail headers", 200],
    ["ai", "Understood: refund status", "confidence 0.97 · order #4471 found", 600],
    ["ok", "Customer record read", "orders DB · refund ₹2,499 issued 28 Nov", 900],
    ["info", "Approved document used", "Refund policy v4 · section 2.3", 1100],
    ["ok", "Reply checked", "every amount and date matches the record", 1500],
    ["sent", "Reply sent, encrypted", "Gmail API · outbox id 99812", 1900],
  ]),
  trace("tr_8f21a9", "Kenji Tanaka", "Refund", "14:31:55", 1100, [
    ["info", "Message received", "website widget · signed in by email code", 0],
    ["ai", "Understood: refund status", "confidence 0.95", 300],
    ["ok", "Customer record read", "refund #R-2291 · ₹3,299", 500],
    ["ok", "Answer checked", "facts match the record", 800],
    ["sent", "Answer streamed", "first words at 0.9 s", 1100],
  ]),
  trace("tr_8f2177", "Aisha Khan", "Complaint", "14:13:10", 1080000, [
    ["info", "Received", "Gmail push", 0],
    ["ok", "Spam check passed", "score 0.2", 200],
    ["ai", "Understood: complaint, escalation", "legal words found", 700],
    ["blocked", "Stopped for a person", "rule: legal words always need approval", 800],
    ["info", "Draft edited by Neha", "2 sentences changed", 1020000],
    ["sent", "Reply sent, encrypted", "approved by Neha Sharma", 1080000],
  ]),
  trace("tr_8f2140", "unknown@spam.example.test", "Spam", "14:31:12", 200, [
    ["info", "Received", "SES inbound", 0],
    ["blocked", "Blocked as spam", "Rspamd score 16.3 · bad link", 200],
    ["info", "Never sent to the AI", "kept 30 days, then deleted", 200],
  ]),
  trace("tr_8f2101", "Arjun Reddy", "Product question", "14:30:46", 1300, [
    ["info", "Message received", "website widget", 0],
    ["ai", "Understood: product question", "confidence 0.93", 300],
    ["info", "Approved document used", "Product sheet Aero 2", 700],
    ["sent", "Answer streamed", "first words at 1.0 s", 1300],
  ]),
  trace("tr_8f20de", "Gopal Shetty", "Billing", "14:29:27", 2400, [
    ["info", "Received", "own mail server (SMTP)", 0],
    ["ok", "Spam check passed", "score 0.1", 200],
    ["ai", "Understood: invoice copy", "confidence 0.91", 600],
    ["ok", "Customer record read", "4 invoices for Nov", 1000],
    ["sent", "Reply sent with 4 PDFs", "encrypted", 2400],
  ]),
];

export const auditEvents: Schemas["AuditEvent"][] = (
  [
    [
      "a1",
      "14:32:08",
      "email",
      "Rahul Mehta",
      "Refund",
      "auto_replied",
      "Auto-replied",
      "tr_8f21c4",
    ],
    [
      "a2",
      "14:31:55",
      "chat",
      "Kenji Tanaka",
      "Refund",
      "auto_replied",
      "Auto-replied",
      "tr_8f21a9",
    ],
    [
      "a3",
      "14:31:40",
      "email",
      "Aisha Khan",
      "Complaint",
      "approved",
      "Approved by Neha",
      "tr_8f2177",
    ],
    [
      "a4",
      "14:31:12",
      "email",
      "unknown@spam.example.test",
      "Spam",
      "blocked",
      "Blocked",
      "tr_8f2140",
    ],
    [
      "a5",
      "14:30:47",
      "chat",
      "Arjun Reddy",
      "Product question",
      "auto_replied",
      "Auto-replied",
      "tr_8f2101",
    ],
    [
      "a6",
      "14:29:30",
      "email",
      "Gopal Shetty",
      "Billing",
      "auto_replied",
      "Auto-replied",
      "tr_8f20de",
    ],
  ] as const
).map(([id, clock, channel, customer, topic, result, result_text, trace_id]) => ({
  id,
  at: at(clock),
  channel,
  customer,
  topic,
  result,
  result_text,
  trace_id,
}));

export type DocumentSeed = Schemas["KbDocument"] & { ready_at?: number };

export function seedDocuments(): DocumentSeed[] {
  const rows: [
    string,
    string,
    string,
    string,
    string,
    string,
    number,
    Schemas["KbDocument"]["status"],
  ][] = [
    ["d1", "Refund policy", "PDF", "6 pages", "v4", "Neha", 3912, "approved"],
    ["d2", "Returns policy", "PDF", "4 pages", "v6", "Neha", 2240, "approved"],
    ["d3", "Delivery FAQ", "Web page", "", "v5", "Rahul", 4108, "approved"],
    ["d4", "Installation policy", "Word", "3 pages", "v3", "Priya", 611, "approved"],
    ["d5", "Winter offers 2026", "Excel", "2 sheets", "v1", "Rahul", 0, "waiting_approval"],
    ["d6", "Refund policy", "PDF", "replaced by v4", "v3", "Neha", 0, "retired"],
  ];
  return rows.map(([id, name, kind, note, version, owner, used_30d, status]) => ({
    id,
    name,
    kind,
    note,
    version,
    owner,
    used_30d,
    status,
  }));
}

export const catalog: Schemas["CatalogEntry"][] = (
  [
    [
      "google",
      "email",
      "Google Workspace",
      "Read and reply from your Gmail mailboxes with instant push updates.",
    ],
    [
      "imap_smtp",
      "email",
      "Your own mail server",
      "Any IMAP or SMTP server. Good for companies that host their own mail.",
    ],
    [
      "ses",
      "email",
      "Amazon SES",
      "Receive and send through AWS email, kept in the Mumbai region.",
    ],
    [
      "chat_widget",
      "chat",
      "MailDesk AI chat widget",
      "Add one line of code to your site. Same knowledge and rules as email.",
    ],
    [
      "own_bot",
      "chat",
      "Your own chatbot",
      "Already have a bot? Send its messages to MailDesk AI by API and get answers back.",
    ],
    ["whatsapp", "chat", "WhatsApp", "WhatsApp Business messages. Planned for phase 2.", "soon"],
    [
      "postgres",
      "customer_data",
      "PostgreSQL",
      "Orders and refunds database. New customers are picked up automatically.",
    ],
    ["mysql", "customer_data", "MySQL", "Connect a read-only user or a replica."],
    ["sqlserver", "customer_data", "SQL Server", "Connect a read-only user or a replica."],
    [
      "rest",
      "customer_data",
      "REST API",
      "Point MailDesk AI at your own customer API, for example a CRM.",
    ],
    [
      "csv",
      "customer_data",
      "File upload",
      "Upload a CSV or Excel file daily if you have no database link.",
    ],
    ["slack", "alerts", "Slack", "Post to a channel when a message waits more than 30 minutes."],
    [
      "email_alerts",
      "alerts",
      "Email alerts",
      "Daily summary and urgent alerts to the team inbox.",
    ],
  ] as [string, Schemas["CatalogEntry"]["group"], string, string, "soon"?][]
).map(([type, group, name, description, status]) => ({
  type,
  group,
  name,
  description,
  status: status ?? "available",
}));

export function seedChannelAccounts(): Schemas["ChannelAccount"][] {
  return [
    {
      id: "ca1",
      type: "google",
      display: "Google Workspace",
      status: "connected",
      detail: "3 mailboxes · support@, billing@, orders@",
      last_sync_at: at("14:30"),
    },
    {
      id: "ca2",
      type: "chat_widget",
      display: "MailDesk AI chat widget",
      status: "connected",
      detail: '<script src="zyrox.chat/w.js">',
      last_sync_at: at("14:30"),
    },
    {
      id: "ca3",
      type: "email_alerts",
      display: "Email alerts",
      status: "connected",
      detail: "team@acme-retail.example",
      last_sync_at: null,
    },
  ];
}

export function seedCustomerSources(): Schemas["CustomerSource"][] {
  return [
    {
      id: "cs1",
      type: "postgres",
      display: "PostgreSQL",
      status: "connected",
      detail: "1,82,430 customers · synced 4 min ago",
      customer_count: 182430,
      last_sync_at: at("14:28"),
    },
    {
      id: "cs2",
      type: "rest",
      display: "REST API",
      status: "pending",
      detail: "Not tested yet",
      customer_count: null,
      last_sync_at: null,
    },
  ];
}

export function seedPolicy(): Schemas["Policy"] {
  const rule = (
    topic: string,
    mode: Schemas["TopicRule"]["mode"],
    min_confidence: number,
    max?: string,
  ) => ({
    topic,
    mode,
    min_confidence,
    max_amount: max ? rupees(max) : null,
  });
  return {
    version: 18,
    pending: null,
    topics: [
      rule("Order status", "auto_send", 0.9),
      rule("Refund", "auto_send", 0.92, "4999"),
      rule("Product question", "auto_send", 0.9),
      rule("Billing", "auto_send", 0.92),
      rule("Delivery issue", "draft", 0.95),
      rule("Complaint", "person", 1),
    ],
  };
}

export const dataSettings: Schemas["DataSettings"] = {
  retention_days: 90,
  max_auto_replies_per_hour: 600,
  region: "ap-south-1",
  kms_key_alias: "acme-kms-07",
};

export const hourly = [180, 420, 690, 820, 870, 760, 610, 700, 640, 520, 380, 240].map(
  (messages, index) => ({ hour: index + 7, messages }),
);

export const overviewByRange: Record<
  string,
  { stats: Schemas["OverviewStats"]; outcomes: Schemas["OutcomeStats"] }
> = {
  today: {
    stats: {
      emails_received: 5124,
      emails_delta_pct: 6,
      chats_answered: 1387,
      chat_first_words_ms_avg: 1200,
      ai_answered_pct: 92,
      waiting_for_approval: 14,
    },
    outcomes: { ai_answered: 4714, sent_to_person: 168, blocked: 242 },
  },
  "7d": {
    stats: {
      emails_received: 34880,
      emails_delta_pct: 4,
      chats_answered: 9402,
      chat_first_words_ms_avg: 1200,
      ai_answered_pct: 91,
      waiting_for_approval: 14,
    },
    outcomes: { ai_answered: 31741, sent_to_person: 1478, blocked: 1661 },
  },
  "30d": {
    stats: {
      emails_received: 146210,
      emails_delta_pct: 11,
      chats_answered: 38960,
      chat_first_words_ms_avg: 1300,
      ai_answered_pct: 90,
      waiting_for_approval: 14,
    },
    outcomes: { ai_answered: 131589, sent_to_person: 7457, blocked: 7164 },
  },
};

export const aiHealth: Schemas["AiHealth"] = {
  gold_accuracy_pct: 96.4,
  avg_email_reply_s: 38,
  guardrail_blocks_today: 21,
  model_version: "qwen-support v3.2",
  drift: "normal",
  gpu_cost_today: rupees("1840"),
  gpu_budget_today: rupees("3000"),
};

export const aiOps: Schemas["AiOps"] = {
  classified_24h: 182,
  auto_share: 0.84,
  latency_p95_ms: 9400,
  error_rate: 0.01,
  eval_accuracy: 0.8,
  eval_labelled: 20,
  pii_redacted_24h: 135,
  pii_by_class_24h: { phone: 62, email: 41, name: 17, upi: 12, pan: 3 },
  recent_calls: [
    {
      at: new Date(Date.now() - 60_000).toISOString(),
      prompt: "classify",
      prompt_version: 4,
      model: "qwen3:4b-instruct",
      mailbox_type: "personal",
      latency_ms: 6200,
      tokens_in: 520,
      tokens_out: 48,
      agreement: 1,
      result: "ok",
      retries: 0,
    },
    {
      at: new Date(Date.now() - 120_000).toISOString(),
      prompt: "assist",
      prompt_version: 2,
      model: "qwen3:4b-instruct",
      mailbox_type: "personal",
      latency_ms: 11800,
      tokens_in: 800,
      tokens_out: 130,
      agreement: null,
      result: "ok",
      retries: 1,
    },
  ],
};

const evalRun = (
  id: number,
  daysAgo: number,
  run: Omit<Schemas["EvalRun"], "id" | "at" | "model" | "backfilled" | "avg_seconds">,
  backfilled = false,
): Schemas["EvalRun"] => ({
  id,
  at: new Date(Date.now() - daysAgo * 86_400_000).toISOString(),
  model: "qwen3:4b-instruct",
  avg_seconds: 7.2,
  backfilled,
  ...run,
});

/** Saved accuracy checks, newest first (counts only). */
export const evalRuns: [Schemas["EvalRun"], Schemas["EvalRun"], ...Schemas["EvalRun"][]] = [
  evalRun(3, 0.1, {
    prompt_version: 5,
    labelled: 720,
    correct: 664,
    accuracy: 0.922,
    human: { correct: 4, total: 5 },
    synthetic: { correct: 529, total: 572 },
    held_out: { correct: 131, total: 143 },
    flagged_for_person: 10,
    by_method: [
      { method: "llm", correct: 456, total: 512 },
      { method: "rule", correct: 208, total: 208 },
    ],
    per_topic: [
      { topic: "Billing", correct: 101, total: 101 },
      { topic: "Delivery", correct: 65, total: 96 },
      { topic: "Orders", correct: 154, total: 155 },
    ],
    top_mistakes: [
      { label: "Delivery", predicted: "Complaints", count: 31 },
      { label: "Refunds", predicted: "Complaints", count: 9 },
      { label: "Other", predicted: "Complaints", count: 5 },
      { label: "Other", predicted: "Delivery", count: 5 },
      { label: "Other", predicted: "Sales", count: 4 },
      { label: "Orders", predicted: "Sales", count: 1 },
    ],
  }),
  evalRun(
    2,
    0.4,
    {
      prompt_version: 4,
      labelled: 720,
      correct: 668,
      accuracy: 0.928,
      human: { correct: 3, total: 5 },
      synthetic: { correct: 520, total: 572 },
      held_out: { correct: 135, total: 143 },
      flagged_for_person: 31,
      by_method: [
        { method: "llm", correct: 460, total: 512 },
        { method: "rule", correct: 208, total: 208 },
      ],
      per_topic: [
        { topic: "Billing", correct: 85, total: 101 },
        { topic: "Delivery", correct: 71, total: 100 },
        { topic: "Orders", correct: 154, total: 155 },
      ],
      top_mistakes: [
        { label: "Delivery", predicted: "Complaints", count: 25 },
        { label: "Billing", predicted: "Complaints", count: 9 },
        { label: "Billing", predicted: "Refunds", count: 7 },
        { label: "Other", predicted: "Sales", count: 6 },
        { label: "Other", predicted: "Delivery", count: 4 },
        { label: "Orders", predicted: "Sales", count: 1 },
      ],
    },
    true,
  ),
  evalRun(
    1,
    2,
    {
      prompt_version: 3,
      labelled: 700,
      correct: 640,
      accuracy: 0.914,
      human: { correct: 3, total: 5 },
      synthetic: { correct: 500, total: 560 },
      held_out: { correct: 137, total: 143 },
      flagged_for_person: 40,
      by_method: [{ method: "llm", correct: 640, total: 700 }],
      per_topic: [{ topic: "Orders", correct: 640, total: 700 }],
      top_mistakes: [{ label: "Delivery", predicted: "Complaints", count: 40 }],
    },
    true,
  ),
  evalRun(
    0,
    4,
    {
      prompt_version: 2,
      labelled: 700,
      correct: 600,
      accuracy: 0.857,
      human: { correct: 3, total: 5 },
      synthetic: { correct: 480, total: 560 },
      held_out: { correct: 130, total: 143 },
      flagged_for_person: 52,
      by_method: [{ method: "llm", correct: 600, total: 700 }],
      per_topic: [{ topic: "Orders", correct: 600, total: 700 }],
      top_mistakes: [{ label: "Delivery", predicted: "Complaints", count: 55 }],
    },
    true,
  ),
];
