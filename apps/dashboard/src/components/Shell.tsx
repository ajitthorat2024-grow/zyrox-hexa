"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  Bell,
  BrainCircuit,
  BookOpen,
  CalendarDays,
  CircleCheck,
  Inbox,
  LayoutGrid,
  Lock,
  LogOut,
  Menu,
  MessageSquare,
  Plug,
  Search,
  ShieldX,
  SlidersHorizontal,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";

import { api, ApiError, unwrap, type Schemas } from "@/api/client";
import { Logo } from "@/components/Logo";
import { DEMO, MOCKING } from "@/components/Providers";
import { cx, ErrorState, Skeleton } from "@/components/ui/basics";
import { formatNumber, initials } from "@/lib/format";
import { LIVE_REFETCH_MS } from "@/lib/query";
import { useRedact } from "@/lib/redact-context";
import { SessionProvider, useSession } from "@/lib/session";

const ROLE_NAMES: Record<Schemas["User"]["role"], string> = {
  admin: "Admin",
  supervisor: "Supervisor",
  agent: "Agent",
  reviewer: "Reviewer",
  ml_lead: "ML lead",
};

interface NavItem {
  href: string;
  label: string;
  icon: LucideIcon;
  badge?: "approvals" | "spam";
  needs?: string; // shown only to people who hold this permission
}

const NAV: { group: string; items: NavItem[] }[] = [
  {
    group: "Work",
    items: [
      { href: "/", label: "Overview", icon: LayoutGrid },
      { href: "/inbox", label: "Inbox", icon: Inbox },
      { href: "/digest", label: "Daily digest", icon: CalendarDays },
      { href: "/approvals", label: "Needs approval", icon: CircleCheck, badge: "approvals" },
      { href: "/spam", label: "Spam", icon: ShieldX, badge: "spam" },
      { href: "/chats", label: "Chats", icon: MessageSquare },
      { href: "/audit", label: "Audit and traces", icon: Activity },
    ],
  },
  {
    group: "Setup",
    items: [
      { href: "/knowledge", label: "Knowledge", icon: BookOpen },
      { href: "/connectors", label: "Connectors", icon: Plug },
      { href: "/ai-health", label: "AI Health", icon: BrainCircuit, needs: "ai:read" },
      { href: "/settings", label: "Settings", icon: SlidersHorizontal },
    ],
  },
];

export const usePendingCount = () =>
  useQuery({
    queryKey: ["review-count"],
    queryFn: () => unwrap(api.GET("/api/v1/review-items/count")),
    refetchInterval: LIVE_REFETCH_MS,
  });

export const useSpamStats = () =>
  useQuery({
    queryKey: ["spam-stats"],
    queryFn: () => unwrap(api.GET("/api/v1/spam/stats")),
    refetchInterval: LIVE_REFETCH_MS,
  });

function NavLinks({ onNavigate }: { onNavigate: () => void }) {
  const pathname = usePathname();
  const { can } = useSession();
  const badges = {
    approvals: usePendingCount().data?.pending,
    spam: useSpamStats().data?.stopped_today,
  };
  return (
    <>
      {NAV.map((section) => (
        <div key={section.group} className="flex flex-col gap-0.5">
          <p className="mx-3 mt-3 mb-1 text-[11px] font-semibold tracking-[0.12em] text-muted uppercase">
            {section.group}
          </p>
          {section.items
            .filter((item) => !item.needs || can(item.needs))
            .map(({ href, label, icon: Icon, badge }) => {
              const active = href === "/" ? pathname === "/" : pathname.startsWith(href);
              const count = badge && badges[badge];
              return (
                <Link
                  key={href}
                  href={href}
                  onClick={onNavigate}
                  aria-current={active ? "page" : undefined}
                  className={cx(
                    "flex min-h-11 items-center gap-3 rounded-[10px] px-3 text-sm whitespace-nowrap no-underline",
                    active
                      ? "bg-orange-pale font-semibold text-orange-deep"
                      : "font-medium text-ink hover:bg-line-soft",
                  )}
                >
                  <Icon size={20} strokeWidth={1.8} aria-hidden="true" />
                  {label}
                  {!!count && (
                    <span
                      className={cx(
                        "ml-auto min-w-[22px] rounded-full px-2 py-0.5 text-center text-xs font-bold",
                        badge === "approvals"
                          ? "bg-orange-text text-white"
                          : "bg-line-soft text-ink-2",
                      )}
                    >
                      {formatNumber(count)}
                    </span>
                  )}
                </Link>
              );
            })}
        </div>
      ))}
      <div className="mt-6 flex items-start gap-2.5 rounded-[14px] bg-green-pale p-3.5 text-green-text">
        <Lock size={20} strokeWidth={1.8} aria-hidden="true" className="mt-0.5 flex-none" />
        <p className="text-[12.5px] leading-snug">
          <strong>Encrypted from inbox to reply.</strong> Data stays in India (AWS Mumbai).
        </p>
      </div>
    </>
  );
}

function Header({ me }: { me: Schemas["Me"] }) {
  const router = useRouter();
  const client = useQueryClient();
  const search = useRef<HTMLInputElement>(null);
  const [notifications, setNotifications] = useState(false);
  const pending = usePendingCount().data?.pending ?? 0;

  useEffect(() => {
    const focusSearch = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement;
      if (event.key !== "/" || target.closest("input, textarea, select, [role=dialog]")) return;
      event.preventDefault();
      search.current?.focus();
    };
    window.addEventListener("keydown", focusSearch);
    return () => window.removeEventListener("keydown", focusSearch);
  }, []);

  // On the Inbox the list and the topic chips follow the box as you type (settled, not per key).
  const pathname = usePathname();
  const settle = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(settle.current), []);
  const typed = (value: string) => {
    if (pathname !== "/inbox") return;
    clearTimeout(settle.current);
    settle.current = setTimeout(() => {
      const next = new URLSearchParams(window.location.search);
      const q = value.trim();
      if (q) next.set("q", q);
      else next.delete("q");
      const query = next.toString();
      router.replace(query ? `/inbox?${query}` : "/inbox", { scroll: false });
    }, 300);
  };

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const q = search.current?.value.trim();
    router.push(q ? `/inbox?q=${encodeURIComponent(q)}` : "/inbox");
  };

  const signOut = async () => {
    await api.POST("/api/v1/auth/logout");
    router.replace("/login");
    // Drop everything cached for this user.
    client.clear();
  };

  return (
    <header className="flex flex-wrap items-center gap-3.5 border-b border-line bg-surface px-4 py-3.5 md:px-8">
      <form
        onSubmit={submit}
        role="search"
        className="flex h-11 max-w-[520px] flex-[1_1_260px] items-center gap-2 rounded-full bg-field px-4"
      >
        <Search size={18} aria-hidden="true" className="text-muted" />
        <label htmlFor="search" className="sr-only">
          Search
        </label>
        <input
          ref={search}
          id="search"
          type="search"
          onChange={(event) => typed(event.target.value)}
          placeholder="Search emails, chats, customers"
          className="min-w-0 flex-1 bg-transparent text-sm"
        />
      </form>
      <span className="inline-flex items-center gap-1.5 rounded-full bg-green-pale px-3 py-1.5 text-[13px] font-semibold text-green-text">
        <Lock size={14} aria-hidden="true" />
        Encrypted from inbox to reply
      </span>
      <RedactToggle />
      <div className="relative ml-auto flex items-center gap-3">
        <button
          type="button"
          aria-label="Notifications"
          aria-expanded={notifications}
          onClick={() => setNotifications((open) => !open)}
          className="grid size-11 place-items-center rounded-full border border-line bg-surface"
        >
          <Bell size={20} strokeWidth={1.8} aria-hidden="true" />
        </button>
        {notifications && (
          <div className="absolute top-13 right-0 z-30 w-64 rounded-box border border-line bg-surface p-4 text-sm">
            {pending ? (
              <Link href="/approvals" onClick={() => setNotifications(false)}>
                {pending} messages need approval
              </Link>
            ) : (
              <p>Nothing new.</p>
            )}
          </div>
        )}
        <span
          aria-hidden="true"
          className="grid size-10 place-items-center rounded-full bg-blue-pale text-sm font-bold text-blue-text"
        >
          {initials(me.user.name)}
        </span>
        <div className="text-[13px] leading-tight">
          <div className="font-semibold">{me.user.name}</div>
          <div className="text-muted">
            {me.tenant.name} · {ROLE_NAMES[me.user.role]}
          </div>
        </div>
        <button
          type="button"
          aria-label="Sign out"
          onClick={() => void signOut()}
          className="grid size-11 place-items-center rounded-full border border-line bg-surface"
        >
          <LogOut size={18} strokeWidth={1.8} aria-hidden="true" />
        </button>
      </div>
    </header>
  );
}

export function Shell({ children }: { children: ReactNode }) {
  const router = useRouter();
  const [menuOpen, setMenuOpen] = useState(false);
  const session = useQuery({
    queryKey: ["me"],
    queryFn: () => unwrap(api.GET("/api/v1/me")),
    staleTime: Infinity,
  });
  const signedOut = session.error instanceof ApiError && session.error.status === 401;

  useEffect(() => {
    if (signedOut) router.replace("/login");
  }, [signedOut, router]);

  if (!session.data) {
    if (session.error && !signedOut) {
      return <ErrorState error={session.error} retry={() => void session.refetch()} />;
    }
    return <Skeleton rows={6} />;
  }

  return (
    <SessionProvider value={session.data}>
      <a
        href="#content"
        className="sr-only focus:not-sr-only focus:fixed focus:z-50 focus:bg-surface focus:p-3"
      >
        Skip to content
      </a>
      <div className="flex min-h-screen flex-col md:flex-row">
        <div className="flex-none border-line bg-surface max-md:border-b md:w-[232px] md:border-r">
          <div className="flex items-center justify-between px-3.5 py-3 md:py-5">
            <Link href="/" className="px-2.5 no-underline">
              <Logo />
            </Link>
            <button
              type="button"
              aria-label="Menu"
              aria-expanded={menuOpen}
              aria-controls="main-menu"
              onClick={() => setMenuOpen((open) => !open)}
              className="grid size-11 place-items-center rounded-box border border-line md:hidden"
            >
              <Menu size={20} aria-hidden="true" />
            </button>
          </div>
          <nav
            id="main-menu"
            aria-label="Main menu"
            className={cx("px-3.5 pb-4 md:block", !menuOpen && "hidden")}
          >
            <NavLinks onNavigate={() => setMenuOpen(false)} />
          </nav>
        </div>
        <div className="flex min-w-0 flex-1 flex-col">
          <Header me={session.data} />
          {MOCKING && (
            <p className="border-b border-line bg-amber-pale px-4 py-1.5 text-[13px] text-amber-text md:px-8">
              {DEMO
                ? "Demo mode: everything here is sample data. Nothing is sent, and changes reset when you reload."
                : "Sign in is real. The screens below still show sample data until their part of the backend is built."}
            </p>
          )}
          <main
            id="content"
            className="flex w-full max-w-[1280px] flex-col gap-5 px-4 pt-7 pb-12 md:px-8"
          >
            {children}
          </main>
        </div>
      </div>
    </SessionProvider>
  );
}

/** For demos: hides card, account, phone and email numbers on screen. Changes nothing stored. */
function RedactToggle() {
  const { on, toggle } = useRedact();
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      onClick={toggle}
      className={cx(
        "inline-flex min-h-9 items-center gap-2 rounded-full border px-3 py-1.5 text-[13px] font-semibold",
        on ? "border-blue-text bg-blue-pale text-blue-text" : "border-line bg-surface text-ink-2",
      )}
    >
      <span
        aria-hidden="true"
        className={cx("inline-block size-2.5 rounded-full", on ? "bg-blue-text" : "bg-muted")}
      />
      Redact PII
    </button>
  );
}
