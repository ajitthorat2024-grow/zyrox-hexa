/**
 * Mock-only figures for the AI Health design (invented; only read when sample mode is on, never
 * from the API schema). Real mode shows "Not measured yet" in their place.
 */
export type JourneyStep = {
  title: string;
  text: string;
  state: "done" | "checkpoint";
  scores?: [string, string, string];
};

export const journeySteps: JourneyStep[] = [
  {
    title: "LLM-first classifier",
    text: "qwen3:4b-instruct running on our own GPU via Ollama. No email leaves the machine.",
    state: "done",
  },
  {
    title: "800-email test set",
    text: "Synthetic “Demo Retail” emails with known answers, split into practice and unseen.",
    state: "done",
  },
  {
    title: "Fast tier with bge-m3",
    text: "Embeddings handle easy, look-alike emails quickly before the LLM.",
    state: "done",
  },
  {
    title: "Prompt v3 · baseline",
    text: "First measured score.",
    state: "checkpoint",
    scores: ["unseen 96%", "practice 89%", "corr. 60%"],
  },
  {
    title: "CLS-FIX + corrections",
    text: "Fixed classification bug; fed human corrections back into the prompt.",
    state: "done",
  },
  {
    title: "Prompt v4 · LIVE",
    text: "Better on practice, stable on unseen.",
    state: "checkpoint",
    scores: ["unseen 94%", "practice 91%", "corr. 60%"],
  },
  {
    title: "Prompt v5 · tested",
    text: "Big jump on corrections, but unseen fell.",
    state: "checkpoint",
    scores: ["unseen 92%", "practice 92%", "corr. 80%"],
  },
];

export const journeyNext: { lead: string; text: string }[] = [
  {
    lead: "Next: fix the “Complaints” bias.",
    text: "Add clear Delivery and Refund examples to the prompt.",
  },
  {
    lead: "Next: bigger, frozen unseen set.",
    text: "Grow to 300+ and never tune on it, so the score stays honest.",
  },
  {
    lead: "Later: fine-tune.",
    text: "Once we have 500+ real corrected emails, train a small adapter (LoRA).",
  },
];

export type SampleStep = {
  name: string;
  p50: string;
  p95: string;
  target: string;
  targetMs: number;
  p95Ms: number;
};

export const sampleSteps = {
  before: [
    {
      name: "Fetch from mailbox",
      p50: "0.4 s",
      p95: "1.1 s",
      target: "2 s",
      p95Ms: 1100,
      targetMs: 2000,
    },
    { name: "Spam filter", p50: "0.1 s", p95: "0.3 s", target: "1 s", p95Ms: 300, targetMs: 1000 },
    {
      name: "PII redaction",
      p50: "0.2 s",
      p95: "0.5 s",
      target: "1 s",
      p95Ms: 500,
      targetMs: 1000,
    },
    {
      name: "Fast tier (bge-m3)",
      p50: "0.3 s",
      p95: "0.8 s",
      target: "1 s",
      p95Ms: 800,
      targetMs: 1000,
    },
  ],
  between: [
    {
      name: "Customer lookup",
      p50: "0.2 s",
      p95: "0.6 s",
      target: "1 s",
      p95Ms: 600,
      targetMs: 1000,
    },
  ],
  after: [
    {
      name: "Guardrail check",
      p50: "0.3 s",
      p95: "0.7 s",
      target: "1 s",
      p95Ms: 700,
      targetMs: 1000,
    },
  ],
} satisfies Record<string, SampleStep[]>;

export const sampleOps = {
  costPerEmail: 0.04,
  leaksFound: 0,
  gpu: {
    models: "qwen3:4b-instruct · bge-m3",
    servedBy: "Ollama · local GPU",
    vramUsedGb: 6.1,
    vramTotalGb: 12,
    busyPercent: 41,
    queued: 3,
    upTime: "99.6%",
  },
};
