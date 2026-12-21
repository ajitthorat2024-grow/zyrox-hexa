"use client";

import { useQuery } from "@tanstack/react-query";
import { Check } from "lucide-react";
import { useState, type FormEvent } from "react";

import { api, unwrap, type Schemas } from "@/api/client";
import {
  Button,
  Card,
  cx,
  DataTable,
  Field,
  H2,
  inputClass,
  Loadable,
  PageHeader,
  Segmented,
  Toggle,
} from "@/components/ui/basics";
import { ConfirmDialog, Modal, ModalActions, type Confirmation } from "@/components/ui/overlays";
import { formatMoney, formatNumber } from "@/lib/format";
import { PII_WORDING } from "@/lib/pii";
import { useAction } from "@/lib/query";
import { useSession } from "@/lib/session";

type Rule = Schemas["TopicRule"];
type Role = Schemas["User"]["role"];

const MODES = [
  { value: "auto_send", label: "Auto-send" },
  { value: "draft", label: "Draft for approval" },
  { value: "person", label: "Always a person" },
] as const;

const ROLES: Record<Exclude<Role, "ml_lead">, [string, string]> = {
  admin: ["Admin", "Everything, including rules and connectors"],
  supervisor: ["Supervisor", "See reports, audit and response times"],
  agent: ["Agent", "Approve drafts, take over chats"],
  reviewer: ["Reviewer", "Fix topics the AI got wrong"],
};

const SECURITY = [
  ["Encrypted at rest", "with your own key (AWS KMS)"],
  ["Encrypted in transit", "on every hop, TLS 1.3"],
  ["Data in India", "· Mumbai, backups in Hyderabad"],
];

type Confirm = (request: Confirmation) => void;

function limitText(rule: Rule) {
  if (rule.mode === "person") return "never auto";
  const amount = rule.max_amount ? `, under ${formatMoney(rule.max_amount)}` : "";
  return `sure ≥ ${Math.round(rule.min_confidence * 100)}%${amount}`;
}

function KillSwitch({ editable, confirm }: { editable: boolean; confirm: Confirm }) {
  const state = useQuery({
    queryKey: ["kill-switch"],
    queryFn: () => unwrap(api.GET("/api/v1/settings/kill-switch")),
  });
  const change = useAction(
    (paused: boolean) => unwrap(api.PUT("/api/v1/settings/kill-switch", { body: { paused } })),
    {
      success: (paused) => (paused ? "All auto-replies are paused." : "Auto-replies are on again."),
      refresh: [["kill-switch"]],
    },
  );
  const loaded = state.data !== undefined;
  const paused = state.data?.paused === true;
  const toggle = (next: boolean) => {
    // Pausing is the safe direction. Turning sending back on needs a confirmation.
    if (next) change.mutate(true);
    else
      confirm({
        title: "Turn auto-replies back on?",
        description:
          "MailDesk AI will start sending replies by itself again, following the rules below.",
        action: "Turn on",
        run: () => change.mutate(false),
      });
  };
  return (
    <section
      aria-labelledby="h-kill"
      className={cx(
        "flex flex-wrap items-center gap-4 rounded-card border px-[22px] py-4",
        paused ? "border-orange-border bg-orange-tint" : "border-line bg-surface",
      )}
    >
      <div className="min-w-[240px] flex-1">
        <H2 id="h-kill">Pause all auto-replies</H2>
        {state.isError ? (
          <div role="alert" className="mt-1 flex flex-wrap items-center gap-3 text-[13.5px]">
            <span className="text-red-text">We could not load this setting.</span>
            <Button onClick={() => void state.refetch()}>Retry</Button>
          </div>
        ) : !loaded ? (
          <div
            aria-busy="true"
            className="mt-2 h-4 w-64 max-w-full animate-pulse rounded bg-line"
          />
        ) : (
          <p className="mt-1 text-[13.5px] text-ink-2">
            {paused
              ? "Paused. Every reply now waits in the approval queue until you turn this off."
              : "Emergency switch. Turn on to stop every automatic email and chat answer at once."}
          </p>
        )}
      </div>
      <Toggle
        label="Pause all auto-replies"
        checked={paused}
        onChange={toggle}
        disabled={!editable || !loaded || change.isPending}
      />
    </section>
  );
}

function Limits({
  rule,
  onSave,
  onClose,
}: {
  rule: Rule;
  onSave: (rule: Rule) => void;
  onClose: () => void;
}) {
  const [percent, setPercent] = useState(String(Math.round(rule.min_confidence * 100)));
  const [amount, setAmount] = useState(rule.max_amount?.amount ?? "");
  const submit = (event: FormEvent) => {
    event.preventDefault();
    onSave({
      ...rule,
      min_confidence: Number(percent) / 100,
      max_amount: amount ? { amount, currency: "INR" } : null,
    });
  };
  return (
    <Modal
      open
      onClose={onClose}
      title={`Limits for ${rule.topic}`}
      description="Making a rule looser needs a second admin to approve it."
    >
      <form onSubmit={submit} className="flex flex-col gap-3">
        <Field label="Send by itself only when at least this sure (%)">
          <input
            type="number"
            required
            min={50}
            max={100}
            className={inputClass}
            value={percent}
            onChange={(e) => setPercent(e.target.value)}
          />
        </Field>
        <Field label="Largest amount in rupees (empty for no amount rule)">
          <input
            type="number"
            min={0}
            step="1"
            className={inputClass}
            value={amount}
            onChange={(e) => setAmount(e.target.value)}
          />
        </Field>
        <ModalActions>
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="primary">
            Save limits
          </Button>
        </ModalActions>
      </form>
    </Modal>
  );
}

function Rules({ editable, confirm }: { editable: boolean; confirm: Confirm }) {
  const { user } = useSession();
  const [editing, setEditing] = useState<Rule | null>(null);
  const policy = useQuery({
    queryKey: ["policy"],
    queryFn: () => unwrap(api.GET("/api/v1/policies/current")),
  });
  const propose = useAction(
    (topics: Rule[]) => unwrap(api.POST("/api/v1/policies/proposals", { body: { topics } })),
    {
      success: (_, result) =>
        result.needs_second_approval
          ? "Saved as a proposal. A second admin must approve it."
          : "Rules updated.",
      refresh: [["policy"]],
    },
  );
  const approve = useAction(
    (id: string) =>
      unwrap(api.POST("/api/v1/policies/proposals/{id}/approve", { params: { path: { id } } })),
    {
      success: "New rules are live.",
      refresh: [["policy"]],
    },
  );

  return (
    <Card className="p-[22px]" aria-labelledby="h-rules">
      <H2 id="h-rules">Auto-reply rules by topic</H2>
      <p className="mt-1.5 mb-2.5 text-[13.5px] text-muted">
        The AI sends by itself only when it is at least this sure and the facts match your records.
      </p>
      <Loadable query={policy} rows={6}>
        {(data) => {
          const pending = data.pending;
          const change = (next: Rule) =>
            propose.mutate(data.topics.map((r) => (r.topic === next.topic ? next : r)));
          const setMode = (rule: Rule, mode: Rule["mode"]) => {
            if (mode !== "auto_send") return change({ ...rule, mode });
            confirm({
              title: `Turn on auto-send for ${rule.topic}?`,
              description:
                "MailDesk AI will send these replies without a person reading them. A second admin must approve.",
              action: "Turn on auto-send",
              run: () => change({ ...rule, mode }),
            });
          };
          return (
            <>
              {pending && (
                <div className="mb-3 flex flex-wrap items-center gap-3 rounded-box bg-amber-pale p-3.5 text-amber-text">
                  <div className="min-w-[220px] flex-1">
                    <p className="font-semibold">
                      A rule change by {pending.proposed_by} is waiting for a second admin
                    </p>
                    <ul className="list-disc pl-5 text-[13px]">
                      {pending.topics
                        .filter(
                          (rule) =>
                            JSON.stringify(rule) !==
                            JSON.stringify(data.topics.find((r) => r.topic === rule.topic)),
                        )
                        .map((rule) => (
                          <li key={rule.topic}>
                            {rule.topic}: {MODES.find((m) => m.value === rule.mode)?.label},{" "}
                            {limitText(rule)}
                          </li>
                        ))}
                    </ul>
                  </div>
                  <Button
                    small
                    disabled={!editable || pending.proposed_by_id === user.id}
                    onClick={() => approve.mutate(pending.id)}
                  >
                    Approve change
                  </Button>
                  {pending.proposed_by_id === user.id && (
                    <p className="w-full text-[13px]">
                      You proposed it, so another admin has to approve.
                    </p>
                  )}
                </div>
              )}
              <ul>
                {data.topics.map((rule) => (
                  <li
                    key={rule.topic}
                    className="flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-line-soft py-3"
                  >
                    <span className="w-[170px] text-[14.5px] font-semibold">{rule.topic}</span>
                    <Segmented
                      soft
                      label={`${rule.topic} mode`}
                      options={[...MODES]}
                      value={rule.mode}
                      disabled={!editable || !!pending || propose.isPending}
                      onChange={(mode) => setMode(rule, mode)}
                    />
                    <span className="ml-auto font-mono text-[13px] text-ink-2">
                      {limitText(rule)}
                    </span>
                    {editable && rule.mode !== "person" && (
                      <Button
                        small
                        disabled={!!pending}
                        aria-label={`Edit limits for ${rule.topic}`}
                        onClick={() => setEditing(rule)}
                      >
                        Edit limits
                      </Button>
                    )}
                  </li>
                ))}
              </ul>
              {editing && (
                <Limits
                  rule={editing}
                  onClose={() => setEditing(null)}
                  onSave={(next) => {
                    setEditing(null);
                    confirm({
                      title: `Change the limits for ${next.topic}?`,
                      description: `New rule: ${limitText(next)}. A looser rule needs a second admin.`,
                      action: "Change limits",
                      run: () => change(next),
                    });
                  }}
                />
              )}
            </>
          );
        }}
      </Loadable>
    </Card>
  );
}

function Invite({ onClose }: { onClose: () => void }) {
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("agent");
  const [link, setLink] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const invite = useAction(
    () => unwrap(api.POST("/api/v1/users/invite", { body: { name, email, role } })),
    {
      refresh: [["users"]],
      onSuccess: (result) => setLink(result.invite_link),
    },
  );
  const submit = (event: FormEvent) => {
    event.preventDefault();
    invite.mutate();
  };
  const copy = () => {
    if (link) void navigator.clipboard.writeText(link).then(() => setCopied(true));
  };
  if (link) {
    return (
      <Modal open onClose={onClose} title="Invite person">
        <div className="flex flex-col gap-3">
          <p className="text-ink-2">
            Share this link with them. It works once and expires in 7 days. We did not send an
            email.
          </p>
          <Field label="Invite link">
            <input
              readOnly
              className={inputClass}
              value={link}
              onFocus={(e) => e.target.select()}
            />
          </Field>
          <ModalActions>
            <Button onClick={copy}>{copied ? "Copied" : "Copy link"}</Button>
            <Button variant="primary" onClick={onClose}>
              Done
            </Button>
          </ModalActions>
        </div>
      </Modal>
    );
  }
  return (
    <Modal open onClose={onClose} title="Invite person">
      <form onSubmit={submit} className="flex flex-col gap-3">
        <Field label="Name">
          <input
            required
            maxLength={100}
            className={inputClass}
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
        </Field>
        <Field label="Work email">
          <input
            type="email"
            required
            className={inputClass}
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />
        </Field>
        <Field label="Role">
          <select
            className={inputClass}
            value={role}
            onChange={(e) => setRole(e.target.value as Role)}
          >
            {Object.entries(ROLES).map(([value, [label]]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </Field>
        <ModalActions>
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="primary" disabled={invite.isPending}>
            Create invite link
          </Button>
        </ModalActions>
      </form>
    </Modal>
  );
}

function Team({ editable, confirm }: { editable: boolean; confirm: Confirm }) {
  const { user: me } = useSession();
  const [inviting, setInviting] = useState(false);
  const users = useQuery({ queryKey: ["users"], queryFn: () => unwrap(api.GET("/api/v1/users")) });
  const update = useAction(
    ({ id, role }: { id: string; role: Role }) =>
      unwrap(api.PATCH("/api/v1/users/{id}", { params: { path: { id } }, body: { role } })),
    { success: "Role changed.", refresh: [["users"]] },
  );
  const remove = useAction(
    (id: string) => unwrap(api.DELETE("/api/v1/users/{id}", { params: { path: { id } } })),
    {
      success: "Removed from the team.",
      refresh: [["users"]],
    },
  );
  return (
    <Card className="flex-[3_1_440px] p-[22px]" aria-labelledby="h-team">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <H2 id="h-team">Team and roles</H2>
        {editable && (
          <Button small onClick={() => setInviting(true)}>
            Invite person
          </Button>
        )}
      </div>
      <Loadable
        query={users}
        isEmpty={(d) => !d.items.length}
        empty={<p className="mt-3 text-muted">No team members yet.</p>}
      >
        {(data) => (
          <DataTable
            label="Team"
            minWidth={520}
            columns={[
              "Name",
              "Role",
              "Can do",
              <span key="a" className="sr-only">
                Remove
              </span>,
            ]}
          >
            {data.items.map((user) => {
              const self = user.id === me.id;
              const role = ROLES[user.role as keyof typeof ROLES];
              return (
                <tr key={user.id}>
                  <td className="font-semibold whitespace-nowrap">{user.name}</td>
                  <td>
                    {editable && !self ? (
                      <select
                        aria-label={`Role of ${user.name}`}
                        className={inputClass}
                        value={user.role}
                        onChange={(e) => {
                          const next = e.target.value as keyof typeof ROLES;
                          confirm({
                            title: `Make ${user.name} ${ROLES[next][0]}?`,
                            description: ROLES[next][1],
                            action: "Change role",
                            run: () => update.mutate({ id: user.id, role: next }),
                          });
                        }}
                      >
                        {Object.entries(ROLES).map(([value, [label]]) => (
                          <option key={value} value={value}>
                            {label}
                          </option>
                        ))}
                      </select>
                    ) : (
                      role?.[0]
                    )}
                  </td>
                  <td className="text-ink-2">{role?.[1]}</td>
                  <td className="text-right">
                    {editable && !self && (
                      <Button
                        small
                        variant="danger-outline"
                        aria-label={`Remove ${user.name}`}
                        onClick={() =>
                          confirm({
                            title: `Remove ${user.name}?`,
                            description: "They will lose access at once.",
                            action: "Remove",
                            variant: "danger",
                            run: () => remove.mutate(user.id),
                          })
                        }
                      >
                        Remove
                      </Button>
                    )}
                  </td>
                </tr>
              );
            })}
          </DataTable>
        )}
      </Loadable>
      {inviting && <Invite onClose={() => setInviting(false)} />}
    </Card>
  );
}

const RETENTION_CHOICES = [
  [7, "7 days"],
  [14, "14 days"],
  [30, "30 days"],
  [60, "60 days"],
  [90, "90 days (recommended)"],
] as const;

function DataForm({
  data,
  editable,
  confirm,
}: {
  data: Schemas["DataSettings"];
  editable: boolean;
  confirm: Confirm;
}) {
  const [retention, setRetention] = useState(data.retention_days);
  const [cap, setCap] = useState(String(data.max_auto_replies_per_hour));
  const save = useAction(
    () =>
      unwrap(
        api.PUT("/api/v1/settings/data", {
          body: { retention_days: retention, max_auto_replies_per_hour: Number(cap) },
        }),
      ),
    { success: "Data settings saved.", refresh: [["data-settings"]] },
  );
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (retention >= data.retention_days) return save.mutate();
    // Shorter retention deletes older mail at the next daily purge, so ask first.
    confirm({
      title: `Keep emails and chats for ${retention} days?`,
      description: `At the next daily clean-up, anything older than ${retention} days is deleted. This cannot be undone.`,
      action: "Shorten retention",
      variant: "danger",
      run: () => save.mutate(),
    });
  };
  const known: [number, string][] = RETENTION_CHOICES.map(([days, label]) => [days, label]);
  const choices: [number, string][] = known.some(([days]) => days === retention)
    ? known
    : [[retention, `${retention} days`], ...known];
  return (
    <form onSubmit={submit} className="mt-4 flex flex-col gap-3">
      <Field label="Keep emails and chats for">
        <select
          className={inputClass}
          disabled={!editable}
          value={retention}
          onChange={(e) => setRetention(Number(e.target.value))}
        >
          {choices.map(([days, label]) => (
            <option key={days} value={days}>
              {label}
            </option>
          ))}
        </select>
      </Field>
      <Field label="Most auto-replies per hour">
        <input
          type="number"
          required
          min={0}
          max={2000}
          step={1}
          className={inputClass}
          disabled={!editable}
          value={cap}
          onChange={(e) => setCap(e.target.value)}
        />
      </Field>
      <dl className="flex flex-col gap-1 text-[13.5px]">
        <div className="flex gap-2">
          <dt className="text-muted">Data location</dt>
          <dd>{data.region}</dd>
        </div>
        <div className="flex gap-2">
          <dt className="text-muted">Encryption key</dt>
          <dd className="font-mono">{data.kms_key_alias}</dd>
        </div>
      </dl>
      {editable && (
        <Button type="submit" disabled={save.isPending}>
          Save data settings
        </Button>
      )}
    </form>
  );
}

function Security({ editable, confirm }: { editable: boolean; confirm: Confirm }) {
  const { can } = useSession();
  const data = useQuery({
    queryKey: ["data-settings"],
    queryFn: () => unwrap(api.GET("/api/v1/settings/data")),
  });
  const health = useQuery({
    queryKey: ["ai-ops"],
    queryFn: () => unwrap(api.GET("/api/v1/ai-ops")),
    enabled: can("ai:read"),
  });
  return (
    <Card className="flex-[2_1_300px] p-[22px]" aria-labelledby="h-sec">
      <H2 id="h-sec">Security and data</H2>
      <ul className="mt-3.5 flex flex-col gap-3">
        {SECURITY.map(([title, text]) => (
          <li key={title} className="flex gap-2.5">
            <Check size={18} aria-hidden="true" className="mt-0.5 flex-none text-green-text" />
            <span>
              <strong>{title}</strong> {text}
            </span>
          </li>
        ))}
        <li className="flex gap-2.5">
          <Check size={18} aria-hidden="true" className="mt-0.5 flex-none text-green-text" />
          <span>
            <strong>PII redacted</strong> <span>{PII_WORDING}</span>
            {health.data && (
              <span className="text-muted">
                {" "}
                · {formatNumber(health.data.pii_redacted_24h)} items in the last 24 hours
              </span>
            )}
          </span>
        </li>
      </ul>
      <Loadable query={data}>
        {(settings) => <DataForm data={settings} editable={editable} confirm={confirm} />}
      </Loadable>
    </Card>
  );
}

export default function SettingsPage() {
  const { can } = useSession();
  const [request, setRequest] = useState<Confirmation | null>(null);
  const editable = can("settings:manage");
  return (
    <>
      <PageHeader
        title="Settings"
        intro="Decide what the AI may send by itself, who is on your team, and how your data is protected."
      />
      {!editable && <p className="text-muted">Only an admin can change these settings.</p>}
      <KillSwitch editable={editable} confirm={setRequest} />
      <Rules editable={editable} confirm={setRequest} />
      <div className="flex flex-wrap items-start gap-4">
        {can("team:read") && <Team editable={editable} confirm={setRequest} />}
        <Security editable={editable} confirm={setRequest} />
      </div>
      <ConfirmDialog request={request} onClose={() => setRequest(null)} />
    </>
  );
}
