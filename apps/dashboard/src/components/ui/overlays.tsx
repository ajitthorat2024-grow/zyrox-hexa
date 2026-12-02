"use client";

import * as Dialog from "@radix-ui/react-dialog";
import { createContext, useCallback, useContext, useState, type ReactNode } from "react";

import { Button, cx, type ButtonVariant } from "./basics";

export function Modal({
  open,
  onClose,
  title,
  description,
  children,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  description?: ReactNode;
  children: ReactNode;
}) {
  return (
    <Dialog.Root open={open} onOpenChange={(next) => !next && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-ink/50" />
        <Dialog.Content
          {...(description ? {} : { "aria-describedby": undefined })}
          className="fixed top-1/2 left-1/2 z-50 max-h-[90vh] w-[min(480px,calc(100vw-24px))] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-card bg-surface p-6"
        >
          <Dialog.Title className="font-display text-lg font-bold">{title}</Dialog.Title>
          {description && (
            <Dialog.Description className="mt-1.5 text-sm text-ink-2">
              {description}
            </Dialog.Description>
          )}
          <div className="mt-4 flex flex-col gap-3">{children}</div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

export const ModalActions = ({ children }: { children: ReactNode }) => (
  <div className="mt-2 flex flex-wrap justify-end gap-2">{children}</div>
);

export interface Confirmation {
  title: string;
  description: ReactNode;
  action: string;
  variant?: ButtonVariant;
  run: () => void;
}

/** Risky actions (UI rules in CLAUDE.md) go through this. */
export function ConfirmDialog({
  request,
  onClose,
}: {
  request: Confirmation | null;
  onClose: () => void;
}) {
  return (
    <Modal
      open={request !== null}
      onClose={onClose}
      title={request?.title ?? ""}
      description={request?.description}
    >
      <ModalActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button
          variant={request?.variant ?? "primary"}
          onClick={() => {
            request?.run();
            onClose();
          }}
        >
          {request?.action}
        </Button>
      </ModalActions>
    </Modal>
  );
}

type ToastTone = "success" | "error";
const ToastContext = createContext<(message: string, tone?: ToastTone) => void>(() => {});
export const useToast = () => useContext(ToastContext);

const TOAST_MS = 6000;

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<{ id: number; message: string; tone: ToastTone }[]>([]);
  const show = useCallback((message: string, tone: ToastTone = "success") => {
    const id = Date.now() + Math.random();
    setToasts((current) => [...current, { id, message, tone }]);
    setTimeout(() => setToasts((current) => current.filter((toast) => toast.id !== id)), TOAST_MS);
  }, []);
  return (
    <ToastContext.Provider value={show}>
      {children}
      <div
        role="status"
        aria-live="polite"
        className="pointer-events-none fixed right-3 bottom-3 z-60 flex w-[min(360px,calc(100vw-24px))] flex-col gap-2"
      >
        {toasts.map((toast) => (
          <p
            key={toast.id}
            className={cx(
              "rounded-box border px-4 py-3 text-sm font-semibold",
              toast.tone === "success"
                ? "border-green-border bg-green-pale text-green-text"
                : "border-red-border bg-red-pale text-red-text",
            )}
          >
            {toast.message}
          </p>
        ))}
      </div>
    </ToastContext.Provider>
  );
}
