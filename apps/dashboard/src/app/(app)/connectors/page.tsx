"use client";

import { useQuery } from "@tanstack/react-query";
import { useState, type FormEvent, type ReactNode } from "react";

import { api, unwrap, type Schemas } from "@/api/client";
import { Button, Chip, cx, Field, inputClass, PageHeader, Skeleton } from "@/components/ui/basics";
import { ConfirmDialog, Modal, ModalActions, type Confirmation } from "@/components/ui/overlays";
import { useAction } from "@/lib/query";
import { useSession } from "@/lib/session";

type Entry = Schemas["CatalogEntry"];
type ChannelType = Schemas["NewChannelAccount"]["type"];
type SourceType = Schemas["NewCustomerSource"]["type"];
type Connection = (Schemas["ChannelAccount"] | Schemas["CustomerSource"]) & { source: boolean };

const GROUPS: { id: Entry["group"]; title: string; sub: string }[] = [
  { id: "email", title: "Email", sub: "Where customer emails come in and replies go out." },
  {
    id: "chat",
    title: "Chat",
    sub: "Answer customers live on your website or inside your own bot.",
  },
  { id: "alerts", title: "Team alerts", sub: "Tell your team when something needs a person." },
];

const SOURCE_GROUP: (typeof GROUPS)[number] = {
  id: "customer_data",
  title: "Customer data",
  sub: "Read-only. MailDesk AI looks up orders, refunds and accounts to answer with real facts.",
};

// Order from design/screens/Connectors.dc.html: Email, Chat, Customer data, Team alerts.
const ORDER = [GROUPS[0]!, GROUPS[1]!, SOURCE_GROUP, GROUPS[2]!];

const TILES: Record<string, [string, string]> = {
  google: ["GW", "bg-blue-pale"],
  imap_smtp: ["SM", "bg-orange-pale"],
  ses: ["SES", "bg-line-soft"],
  chat_widget: ["ZX", "bg-orange-pale"],
  own_bot: ["API", "bg-green-pale"],
  whatsapp: ["WA", "bg-line-soft"],
  postgres: ["PG", "bg-blue-pale"],
  mysql: ["MY", "bg-amber-pale"],
  sqlserver: ["SQL", "bg-line-soft"],
  rest: ["API", "bg-green-pale"],
  csv: ["CSV", "bg-orange-pale"],
  slack: ["SL", "bg-blue-pale"],
  email_alerts: ["@", "bg-green-pale"],
};

interface Input {
  name: string;
  label: string;
  type?: string;
}

const database: Input[] = [
  { name: "host", label: "Host" },
  { name: "port", label: "Port", type: "number" },
  { name: "database", label: "Database name" },
  { name: "user", label: "Read-only user" },
  { name: "password", label: "Password (kept in the secrets vault)", type: "password" },
];

const FORMS: Record<string, Input[]> = {
  google: [],
  imap_smtp: [
    { name: "host", label: "IMAP and SMTP host" },
    { name: "port", label: "Port", type: "number" },
    { name: "user", label: "Mailbox address", type: "email" },
    { name: "password", label: "Password (kept in the secrets vault)", type: "password" },
  ],
  ses: [{ name: "address", label: "Receiving address", type: "email" }],
  chat_widget: [{ name: "site", label: "Website address", type: "url" }],
  own_bot: [{ name: "webhook", label: "Your webhook URL", type: "url" }],
  postgres: database,
  mysql: database,
  sqlserver: database,
  rest: [
    { name: "url", label: "API base URL", type: "url" },
    { name: "token", label: "Access token", type: "password" },
  ],
  csv: [{ name: "name", label: "Name for this file feed" }],
  slack: [{ name: "webhook", label: "Slack webhook URL", type: "password" }],
  email_alerts: [{ name: "address", label: "Team inbox", type: "email" }],
};

const MAPPING: Input[] = [
  { name: "email", label: "Column with customer email" },
  { name: "phone", label: "Column with customer phone" },
  { name: "order_id", label: "Column with order ID" },
];

const REFRESH = [["channel-accounts"], ["customer-sources"]];
const EMBED = '<script src="https://zyrox.chat/w.js" async></script>';

function Connect({ entry, onClose }: { entry: Entry; onClose: () => void }) {
  const isSource = entry.group === "customer_data";
  const [values, setValues] = useState<Record<string, string>>({});
  const [mapping, setMapping] = useState<Record<string, string>>({
    email: "customers.email",
    phone: "customers.phone",
    order_id: "orders.id",
  });
  const [apiKey, setApiKey] = useState("");

  const sourceBody = { type: entry.type as SourceType, config: values, mapping };
  const test = useAction(() =>
    unwrap(api.POST("/api/v1/customer-sources/test", { body: sourceBody })),
  );
  const save = useAction(
    async () => {
      if (isSource) {
        await unwrap(api.POST("/api/v1/customer-sources", { body: sourceBody }));
        return null;
      }
      const account = await unwrap(
        api.POST("/api/v1/channel-accounts", {
          body: { type: entry.type as ChannelType, config: values },
        }),
      );
      if (entry.type !== "own_bot") return null;
      return unwrap(
        api.POST("/api/v1/channel-accounts/{id}/api-key", { params: { path: { id: account.id } } }),
      );
    },
    {
      success: `${entry.name} connected.`,
      refresh: REFRESH,
      onSuccess: (key) => (key ? setApiKey(key.api_key) : onClose()),
    },
  );

  const field = (
    input: Input,
    source: Record<string, string>,
    update: (next: Record<string, string>) => void,
  ) => (
    <Field key={input.name} label={input.label}>
      <input
        required
        type={input.type ?? "text"}
        autoComplete={input.type === "password" ? "new-password" : "off"}
        className={inputClass}
        value={source[input.name] ?? ""}
        onChange={(e) => {
          update({ ...source, [input.name]: e.target.value });
          test.reset();
        }}
      />
    </Field>
  );
  const submit = (event: FormEvent) => {
    event.preventDefault();
    save.mutate();
  };

  if (apiKey) {
    return (
      <Modal
        open
        onClose={onClose}
        title="Your API key"
        description="Copy it now. We show it only once."
      >
        <code className="rounded-box bg-surface-2 p-3 font-mono text-[13px] break-all">
          {apiKey}
        </code>
        <ModalActions>
          <Button variant="primary" onClick={onClose}>
            I have saved it
          </Button>
        </ModalActions>
      </Modal>
    );
  }

  // A database must prove it is read-only before it can be saved.
  const needsTest = isSource && entry.type !== "csv";
  return (
    <Modal open onClose={onClose} title={`Connect ${entry.name}`} description={entry.description}>
      <form onSubmit={submit} className="flex flex-col gap-3">
        {(FORMS[entry.type] ?? []).map((input) => field(input, values, setValues))}
        {entry.type === "google" && (
          <p>
            You will be asked by Google to allow MailDesk AI to read and send mail for your
            mailboxes.
          </p>
        )}
        {entry.type === "chat_widget" && (
          <p>
            Add this line to your site:{" "}
            <code className="font-mono text-[13px] break-all">{EMBED}</code>
          </p>
        )}
        {isSource && (
          <fieldset className="flex flex-col gap-3">
            <legend className="mb-2 font-semibold">Match your columns</legend>
            {MAPPING.map((input) => field(input, mapping, setMapping))}
          </fieldset>
        )}
        <div role="status">
          {test.data && (
            <p
              className={cx(
                "rounded-box p-3",
                test.data.ok ? "bg-green-pale text-green-text" : "bg-red-pale text-red-text",
              )}
            >
              {test.data.detail}
            </p>
          )}
        </div>
        <ModalActions>
          <Button onClick={onClose}>Cancel</Button>
          {needsTest && (
            <Button disabled={test.isPending} onClick={() => test.mutate()}>
              Test connection
            </Button>
          )}
          <Button
            type="submit"
            variant="primary"
            disabled={save.isPending || (needsTest && !test.data?.ok)}
          >
            {entry.type === "google" ? "Continue to Google" : "Connect"}
          </Button>
        </ModalActions>
      </form>
    </Modal>
  );
}

const CHECK_WORDS: Record<Schemas["SourceCheck"]["name"], [string, string]> = {
  connect: ["Reached your database", "Could not reach your database"],
  read_only: ["User is read-only", "User can write, please give a read-only user"],
  sample_lookup: ["Found a sample customer", "Could not look up a customer"],
};

/** Pass or fail in words for each check, then a summary. Never any config or error text. */
function SourceChecks({ result }: { result: Schemas["SourceTestResult"] }) {
  return (
    <div className="flex flex-col gap-2">
      <ul className="flex flex-col gap-1 text-[14px]">
        {result.checks.map((check) => (
          <li key={check.name}>
            <strong>{check.passed ? "Passed" : "Failed"}:</strong>{" "}
            {CHECK_WORDS[check.name][check.passed ? 0 : 1]}
          </li>
        ))}
      </ul>
      <p
        className={cx(
          "rounded-box p-3",
          result.ok ? "bg-green-pale text-green-text" : "bg-red-pale text-red-text",
        )}
      >
        {result.ok
          ? `All checks passed.${result.customer_count === null ? "" : ` ${result.customer_count.toLocaleString("en-IN")} customers found.`}`
          : "Some checks failed. Nothing was changed."}
      </p>
    </div>
  );
}

function Manage({
  entry,
  connection,
  onClose,
}: {
  entry: Entry;
  connection: Connection;
  onClose: () => void;
}) {
  const [confirm, setConfirm] = useState(false);
  const path = { params: { path: { id: connection.id } } };
  const test = useAction(() => unwrap(api.POST("/api/v1/channel-accounts/{id}/test", path)));
  const sourceTest = useAction(() => unwrap(api.POST("/api/v1/customer-sources/{id}/test", path)), {
    refresh: [["customer-sources"]],
  });
  const disconnect = useAction(
    () =>
      connection.source
        ? unwrap(api.DELETE("/api/v1/customer-sources/{id}", path))
        : unwrap(api.DELETE("/api/v1/channel-accounts/{id}", path)),
    { success: `${entry.name} disconnected.`, refresh: REFRESH, onSuccess: onClose },
  );
  const confirmation: Confirmation | null = confirm
    ? {
        title: `Disconnect ${entry.name}?`,
        description: "Syncing stops within a minute. You can connect it again later.",
        action: "Disconnect",
        variant: "danger",
        run: () => disconnect.mutate(),
      }
    : null;
  return (
    <>
      <Modal open={!confirm} onClose={onClose} title={entry.name} description={connection.detail}>
        <div role="status">
          {test.data && (
            <p className="rounded-box bg-green-pale p-3 text-green-text">{test.data.detail}</p>
          )}
          {sourceTest.data && <SourceChecks result={sourceTest.data} />}
        </div>
        <ModalActions>
          {!connection.source && <Button onClick={() => test.mutate()}>Test connection</Button>}
          {connection.source && (
            <Button
              disabled={sourceTest.isPending}
              onClick={() => {
                sourceTest.reset();
                sourceTest.mutate();
              }}
            >
              {sourceTest.isPending ? "Testing..." : "Test connection"}
            </Button>
          )}
          <Button variant="danger-outline" onClick={() => setConfirm(true)}>
            Disconnect
          </Button>
          <Button variant="primary" onClick={onClose}>
            Done
          </Button>
        </ModalActions>
      </Modal>
      <ConfirmDialog request={confirmation} onClose={() => setConfirm(false)} />
    </>
  );
}

function ConnectorCard({
  entry,
  connection,
  canManage,
  onConnect,
  onManage,
}: {
  entry: Entry;
  connection?: Connection;
  canManage: boolean;
  onConnect: () => void;
  onManage: () => void;
}) {
  const [abbr, tile] = TILES[entry.type] ?? ["?", "bg-line-soft"];
  const failing = connection?.status === "failing";
  return (
    <li
      className={cx(
        "flex flex-col gap-3 rounded-2xl border bg-surface p-[18px]",
        failing ? "border-red-border" : connection ? "border-green-border" : "border-line",
      )}
    >
      <div className="flex items-center gap-3">
        <span
          aria-hidden="true"
          className={cx(
            "grid size-11 flex-none place-items-center rounded-box font-display font-bold",
            tile,
          )}
        >
          {abbr}
        </span>
        <div className="min-w-0 flex-1">
          <h3 className="text-[15px] font-bold">{entry.name}</h3>
          {failing ? (
            <Chip tone="danger">Not working</Chip>
          ) : connection?.status === "pending" ? (
            <Chip tone="waiting">Waiting for a test</Chip>
          ) : connection ? (
            <Chip tone="success">Connected</Chip>
          ) : entry.status === "soon" ? (
            <Chip tone="waiting">Coming soon</Chip>
          ) : (
            <Chip>Not connected</Chip>
          )}
        </div>
      </div>
      <p className="flex-1 text-[13.5px] text-ink-2">{entry.description}</p>
      {connection && (
        <p className="font-mono text-[12.5px] wrap-anywhere text-muted">{connection.detail}</p>
      )}
      {canManage && connection && (
        <Button onClick={onManage} aria-label={`Manage ${entry.name}`}>
          Manage
        </Button>
      )}
      {canManage && !connection && entry.status === "available" && (
        <Button variant="primary" onClick={onConnect} aria-label={`Connect ${entry.name}`}>
          Connect
        </Button>
      )}
    </li>
  );
}

/** Fixed words only: a failed section never shows the server's error text. */
function SectionError({ retry }: { retry: () => void }) {
  return (
    <div role="alert" className="flex flex-col items-start gap-2 rounded-box bg-red-pale p-3">
      <p className="font-semibold text-red-text">We could not load this</p>
      <Button onClick={retry}>Try again</Button>
    </div>
  );
}

export default function ConnectorsPage() {
  const { can } = useSession();
  const [connecting, setConnecting] = useState<Entry | null>(null);
  const [managing, setManaging] = useState<{ entry: Entry; connection: Connection } | null>(null);
  const catalog = useQuery({
    queryKey: ["catalog"],
    queryFn: () => unwrap(api.GET("/api/v1/connectors/catalog")),
  });
  const accounts = useQuery({
    queryKey: ["channel-accounts"],
    queryFn: () => unwrap(api.GET("/api/v1/channel-accounts")),
  });
  const sources = useQuery({
    queryKey: ["customer-sources"],
    queryFn: () => unwrap(api.GET("/api/v1/customer-sources")),
  });

  const connections: Connection[] = [
    ...(accounts.data?.items ?? []).map((a) => ({ ...a, source: false })),
    ...(sources.data?.items ?? []).map((s) => ({ ...s, source: true })),
  ];
  const connectionFor = (entry: Entry) =>
    connections.find(
      (c) => c.type === entry.type && c.source === (entry.group === "customer_data"),
    );
  // Without the catalog, a saved source still shows from its own type and display name.
  const sourceEntries: Entry[] | undefined = catalog.data
    ? catalog.data.items.filter((entry) => entry.group === "customer_data")
    : sources.data?.items.map((s) => ({
        type: s.type,
        name: s.display,
        group: "customer_data" as const,
        status: "available" as const,
        description: "",
      }));
  const cards = (entries: Entry[]) => (
    <ul className="grid grid-cols-[repeat(auto-fill,minmax(min(260px,100%),1fr))] gap-3.5">
      {entries.map((entry) => {
        const connection = connectionFor(entry);
        return (
          <ConnectorCard
            key={entry.type}
            entry={entry}
            connection={connection}
            canManage={can("connectors:manage")}
            onConnect={() => setConnecting(entry)}
            onManage={() => connection && setManaging({ entry, connection })}
          />
        );
      })}
    </ul>
  );
  const section = (group: (typeof GROUPS)[number], body: ReactNode) => (
    <section key={group.id} aria-labelledby={`g-${group.id}`} className="mt-1 flex flex-col gap-3">
      <div>
        <h2 id={`g-${group.id}`} className="font-display text-[19px] font-bold">
          {group.title}
        </h2>
        <p className="text-[13.5px] text-muted">{group.sub}</p>
      </div>
      {body}
    </section>
  );
  const failed = [catalog, accounts].filter((q) => q.error);
  const retry = (queries: { refetch: () => unknown }[]) => () =>
    queries.forEach((q) => void q.refetch());

  return (
    <>
      <PageHeader
        title="Connectors"
        intro="Plug MailDesk AI into your mailboxes, your chat and your customer database. Every link is encrypted, and databases are read-only."
      />
      {!can("connectors:manage") && (
        <p className="text-muted">Only an admin can add or remove connectors.</p>
      )}
      {ORDER.map((group) => {
        if (group.id === SOURCE_GROUP.id) {
          return section(
            SOURCE_GROUP,
            sources.error && !sources.data ? (
              <SectionError retry={retry([sources])} />
            ) : sourceEntries ? (
              cards(sourceEntries)
            ) : (
              <Skeleton rows={3} />
            ),
          );
        }
        if (catalog.data && accounts.data) {
          return section(
            group,
            cards(catalog.data.items.filter((entry) => entry.group === group.id)),
          );
        }
        // Not loaded: one error or one skeleton in place of the mail groups, no headings.
        if (group.id !== ORDER[0]!.id) return null;
        return failed.length > 0 ? (
          <SectionError key="mail-error" retry={retry(failed)} />
        ) : (
          <Skeleton key="mail-loading" rows={8} />
        );
      })}
      {connecting && <Connect entry={connecting} onClose={() => setConnecting(null)} />}
      {managing && <Manage {...managing} onClose={() => setManaging(null)} />}
    </>
  );
}
