"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Activity, BookOpen, Lock } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import { api, unwrap } from "@/api/client";
import { Logo } from "@/components/Logo";
import { MOCKING } from "@/components/Providers";
import { Button, Field, inputClass } from "@/components/ui/basics";

const PROMISES = [
  {
    icon: Lock,
    tile: "bg-green-pale",
    title: "Encrypted from inbox to reply.",
    text: "Data stays in India.",
  },
  {
    icon: BookOpen,
    tile: "bg-blue-pale",
    title: "Facts, not guesses.",
    text: "Every reply is checked against your records.",
  },
  {
    icon: Activity,
    tile: "bg-orange-pale",
    title: "Full audit trail.",
    text: "See why the AI said every word.",
  },
];

type Step = "password" | "code" | "forgot";

function SignInForm() {
  const router = useRouter();
  const client = useQueryClient();
  const [step, setStep] = useState<Step>("password");
  const [email, setEmail] = useState(MOCKING ? "neha@acmeretail.in" : "");
  const [password, setPassword] = useState("");
  const [remember, setRemember] = useState(true);
  const [code, setCode] = useState("");
  const [notice, setNotice] = useState("");

  const login = useMutation({
    mutationFn: () =>
      unwrap(api.POST("/api/v1/auth/login", { body: { email, password, remember } })),
    // No session exists until the two-step code is checked.
    onSuccess: (result) => (result.mfa_required ? setStep("code") : router.replace("/")),
  });
  const verify = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/auth/mfa/verify", { body: { code } })),
    onSuccess: () => {
      client.clear();
      router.replace("/");
    },
  });
  const forgot = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/auth/password/forgot", { body: { email } })),
    onSuccess: () => {
      setNotice("If that email has an account, we sent a link to reset the password.");
      setStep("password");
    },
  });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    setNotice("");
    if (step === "password") login.mutate();
    else if (step === "code") verify.mutate();
    else forgot.mutate();
  };

  const error = { password: login.error, code: verify.error, forgot: forgot.error }[step];
  const busy = login.isPending || verify.isPending || forgot.isPending;
  const heading = { password: "Sign in", code: "Two-step code", forgot: "Reset your password" }[
    step
  ];
  const intro = {
    password: "Welcome back to your support workspace.",
    code: "Enter the 6-digit code from your authenticator app.",
    forgot: "We will email you a link.",
  }[step];

  return (
    <form
      onSubmit={submit}
      className="flex w-full max-w-[420px] flex-col gap-4 rounded-[22px] border border-line bg-surface p-6 sm:p-9"
    >
      <div>
        <h2 className="font-display text-[26px] font-bold">{heading}</h2>
        <p className="mt-1.5 text-sm text-muted">{intro}</p>
      </div>

      {step === "password" && (
        <>
          <Button
            className="min-h-12"
            onClick={() =>
              MOCKING
                ? setNotice("Google sign-in needs the server. Use the email form in demo mode.")
                : window.location.assign(
                    new URL("/api/v1/auth/google/start", window.location.origin),
                  )
            }
          >
            <span aria-hidden="true" className="font-display text-lg font-bold text-blue">
              G
            </span>
            Continue with Google Workspace
          </Button>
          <p className="text-center text-[13px] text-muted">or with your work email</p>
        </>
      )}

      {step !== "code" && (
        <Field label="Work email">
          <input
            type="email"
            required
            autoComplete="username"
            className={inputClass}
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />
        </Field>
      )}
      {step === "password" && (
        <>
          <div className="flex flex-col gap-1.5">
            <div className="flex items-center justify-between gap-2">
              <label htmlFor="password" className="text-[13px] font-semibold">
                Password
              </label>
              <button
                type="button"
                className="min-h-6 text-[13px] text-blue-link underline"
                onClick={() => setStep("forgot")}
              >
                Forgot password?
              </button>
            </div>
            <input
              id="password"
              type="password"
              required
              autoComplete="current-password"
              className={inputClass}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </div>
          <label className="flex min-h-11 items-center gap-2.5 text-sm text-ink-2">
            <input
              type="checkbox"
              className="size-[18px] accent-orange-text"
              checked={remember}
              onChange={(e) => setRemember(e.target.checked)}
            />
            Keep me signed in on this device
          </label>
        </>
      )}
      {step === "code" && (
        <Field label="6-digit code">
          <input
            inputMode="numeric"
            autoComplete="one-time-code"
            pattern="\d{6}"
            maxLength={6}
            required
            autoFocus
            className={`${inputClass} text-center font-mono text-lg tracking-[0.4em]`}
            value={code}
            onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))}
          />
        </Field>
      )}

      {error && (
        <p role="alert" className="rounded-box bg-red-pale px-3 py-2.5 text-sm text-red-text">
          {error.message}
        </p>
      )}
      {notice && (
        <p role="status" className="rounded-box bg-blue-pale px-3 py-2.5 text-sm text-blue-text">
          {notice}
        </p>
      )}

      <Button type="submit" variant="primary" className="min-h-12" disabled={busy}>
        {{ password: "Sign in", code: "Verify", forgot: "Send reset link" }[step]}
      </Button>
      {step !== "password" && <Button onClick={() => setStep("password")}>Back to sign in</Button>}
      <p className="text-center text-[12.5px] text-muted">
        {MOCKING
          ? "Demo mode: any password and any 6-digit code work."
          : "A two-step code is needed after sign in."}
      </p>
    </form>
  );
}

export default function LoginPage() {
  return (
    <main className="flex min-h-screen flex-wrap">
      <section className="relative flex flex-[1_1_460px] flex-col gap-10 overflow-hidden bg-orange-tint px-6 py-10 sm:px-16 sm:py-14">
        <div
          aria-hidden="true"
          className="absolute -right-30 -bottom-30 size-[360px] rounded-full bg-green-pale"
        />
        <div className="relative">
          <Logo size={40} wordSize={26} />
        </div>
        <div className="relative max-w-[520px]">
          <h1 className="font-display text-4xl leading-[1.05] font-bold tracking-[-0.025em] sm:text-5xl">
            AI answers every customer.{" "}
            <span className="text-orange-text">You approve only what matters.</span>
          </h1>
          <p className="mt-4 text-[17px] text-ink-2">
            ZYROX reads every email and chat, answers from your approved documents and each
            customer&apos;s own records, and sends you only the messages that need a human.
          </p>
        </div>
        <ul className="relative flex max-w-[520px] flex-col gap-3.5">
          {PROMISES.map(({ icon: Icon, tile, title, text }) => (
            <li
              key={title}
              className="flex items-center gap-3.5 rounded-[14px] bg-surface px-4 py-3.5"
            >
              <span className={`grid size-10 flex-none place-items-center rounded-box ${tile}`}>
                <Icon size={20} strokeWidth={1.8} aria-hidden="true" />
              </span>
              <span className="text-[15px]">
                <strong>{title}</strong> {text}
              </span>
            </li>
          ))}
        </ul>
      </section>
      <section className="flex flex-[1_1_420px] items-center justify-center px-4 py-10 sm:px-8">
        <SignInForm />
      </section>
    </main>
  );
}
