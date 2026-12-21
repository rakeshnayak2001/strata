/** Small styled building blocks shared by the app pages. */

import type { ButtonHTMLAttributes, ReactNode } from "react";

import { CopyButtonClient } from "@/components/ui/copy-button";
import { cx } from "@/lib/format";

export function Button({
  variant = "default",
  className,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "default" | "primary" | "ghost" | "danger";
}) {
  return (
    <button
      className={cx(
        "inline-flex items-center justify-center gap-2 rounded-full px-4 py-2 text-sm transition-colors",
        "focus-visible:outline-amber focus-visible:outline-2 focus-visible:outline-offset-2 disabled:cursor-not-allowed disabled:opacity-40",
        variant === "primary" && "bg-amber text-ink hover:bg-amber-deep font-medium",
        variant === "default" && "border-line hover:border-muted text-paper border",
        variant === "ghost" && "text-muted hover:text-paper",
        variant === "danger" && "border border-red-900/60 text-red-300 hover:bg-red-950/40",
        className,
      )}
      {...props}
    />
  );
}

export function Card({ className, children }: { className?: string; children: ReactNode }) {
  return (
    <div className={cx("border-line bg-ink-soft/60 rounded-2xl border", className)}>{children}</div>
  );
}

export function Eyebrow({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <p className={cx("text-muted font-mono text-[11px] tracking-[0.25em] uppercase", className)}>
      {children}
    </p>
  );
}

export function PageTitle({
  eyebrow,
  title,
  children,
}: {
  eyebrow: string;
  title: ReactNode;
  children?: ReactNode;
}) {
  return (
    <header className="mb-8 flex flex-col gap-3">
      <Eyebrow>{eyebrow}</Eyebrow>
      <h1 className="font-serif text-4xl leading-none md:text-5xl">{title}</h1>
      {children && <div className="text-muted max-w-2xl">{children}</div>}
    </header>
  );
}

export function Badge({
  tone = "neutral",
  children,
  title,
}: {
  tone?: "neutral" | "good" | "warn" | "bad" | "accent";
  children: ReactNode;
  title?: string;
}) {
  return (
    <span
      title={title}
      className={cx(
        "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 font-mono text-[11px]",
        tone === "neutral" && "border-line text-muted",
        tone === "good" && "border-emerald-800/70 bg-emerald-950/40 text-emerald-300",
        tone === "warn" && "border-amber-deep/50 bg-amber/10 text-amber",
        tone === "bad" && "border-red-900/70 bg-red-950/40 text-red-300",
        tone === "accent" && "border-amber/40 text-amber",
      )}
    >
      {children}
    </span>
  );
}

export function Spinner({ className }: { className?: string }) {
  return (
    <span
      aria-hidden
      className={cx(
        "border-line border-t-amber inline-block size-4 animate-spin rounded-full border-2",
        className,
      )}
    />
  );
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="border-line text-muted rounded-2xl border border-dashed px-6 py-12 text-center">
      <p className="text-paper font-serif text-2xl">{title}</p>
      {children && <div className="mx-auto mt-2 max-w-md text-sm">{children}</div>}
    </div>
  );
}

export function ErrorNote({ error }: { error: unknown }) {
  if (!error) return null;
  const message = error instanceof Error ? error.message : String(error);
  return (
    <p
      role="alert"
      className="rounded-xl border border-red-900/60 bg-red-950/30 px-4 py-3 text-sm text-red-200"
    >
      {message}
    </p>
  );
}

export function Stat({
  label,
  value,
  hint,
}: {
  label: string;
  value: ReactNode;
  hint?: ReactNode;
}) {
  return (
    <Card className="flex flex-col gap-1 p-5">
      <Eyebrow>{label}</Eyebrow>
      <p className="font-serif text-4xl leading-tight">{value}</p>
      {hint && <p className="text-muted text-xs">{hint}</p>}
    </Card>
  );
}

export function CopyButton({ text, label = "Copy" }: { text: string; label?: string }) {
  return <CopyButtonClient text={text} label={label} />;
}
