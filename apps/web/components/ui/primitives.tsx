/** Small building blocks shared by the app screens. */

import type {
  ButtonHTMLAttributes,
  InputHTMLAttributes,
  ReactNode,
  SelectHTMLAttributes,
} from "react";

import { CopyButtonClient } from "@/components/ui/copy-button";
import { Icon } from "@/components/ui/icons";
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
        "inline-flex min-h-10 items-center justify-center gap-2 rounded-md px-4 text-[15px] font-semibold transition-colors",
        "disabled:cursor-not-allowed disabled:opacity-45",
        variant === "primary" && "bg-ink enabled:hover:bg-pass text-white",
        variant === "default" && "border-ink/35 enabled:hover:border-ink bg-ground border",
        variant === "ghost" && "enabled:hover:bg-tint",
        variant === "danger" &&
          "text-fail border-fail/40 enabled:hover:bg-fail border enabled:hover:text-white",
        className,
      )}
      {...props}
    />
  );
}

const FIELD =
  "border-ink/35 hover:border-ink bg-ground placeholder:text-soft min-h-10 rounded-md border px-3 text-[15px] transition-colors";

export function Input({ className, ...props }: InputHTMLAttributes<HTMLInputElement>) {
  return <input className={cx(FIELD, "min-w-0", className)} {...props} />;
}

export function Select({ className, children, ...props }: SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <span className={cx("relative inline-flex", className)}>
      <select className={cx(FIELD, "w-full appearance-none truncate pr-9")} {...props}>
        {children}
      </select>
      <Icon name="down" className="pointer-events-none absolute top-1/2 right-3 -translate-y-1/2" />
    </span>
  );
}

/** A work area. Areas are told apart by ground, not by boxes inside boxes. */
export function Panel({ className, children }: { className?: string; children: ReactNode }) {
  return <section className={cx("bg-tint rounded-lg p-5", className)}>{children}</section>;
}

export function PageTitle({ title, children }: { title: ReactNode; children?: ReactNode }) {
  return (
    <header className="mb-8 flex flex-col gap-2">
      <h1 className="text-[2rem] leading-tight">{title}</h1>
      {children && <div className="text-soft max-w-[58ch]">{children}</div>}
    </header>
  );
}

const TONES = {
  neutral: "text-soft",
  good: "text-pass",
  warn: "text-warn",
  bad: "text-fail",
} as const;

/** A state in words, with an icon where it is a verdict. */
export function Status({
  tone = "neutral",
  children,
  title,
}: {
  tone?: keyof typeof TONES;
  children: ReactNode;
  title?: string;
}) {
  return (
    <span
      title={title}
      className={cx("inline-flex items-center gap-1 text-sm font-semibold", TONES[tone])}
    >
      {tone === "good" && <Icon name="check" />}
      {tone === "bad" && <Icon name="cross" />}
      {children}
    </span>
  );
}

export function Spinner({ className }: { className?: string }) {
  return (
    <span
      role="progressbar"
      aria-label="Loading"
      className={cx(
        "border-line border-t-ink inline-block size-4 animate-spin rounded-full border-2",
        className,
      )}
    />
  );
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="flex flex-col gap-1 py-6">
      <p className="font-sign text-xl font-bold">{title}</p>
      {children && <div className="text-soft max-w-[60ch]">{children}</div>}
    </div>
  );
}

export function ErrorNote({ error }: { error: unknown }) {
  if (!error) return null;
  const message = error instanceof Error ? error.message : String(error);
  return (
    <p role="alert" className="text-fail bg-fail/8 rounded-md px-4 py-3 text-[15px]">
      {message}
    </p>
  );
}

/** Label and value pairs in a row, for facts about one thing. */
export function Facts({
  items,
  className,
}: {
  items: { label: string; value: ReactNode; note?: ReactNode }[];
  className?: string;
}) {
  return (
    <dl className={cx("flex flex-wrap gap-x-10 gap-y-4", className)}>
      {items.map((i) => (
        <div key={i.label}>
          <dt className="text-soft text-sm">{i.label}</dt>
          <dd className="text-lg font-semibold tabular-nums">
            {i.value}
            {i.note && <span className="text-soft ml-2 text-sm font-normal">{i.note}</span>}
          </dd>
        </div>
      ))}
    </dl>
  );
}

export function CopyButton({ text, label = "Copy" }: { text: string; label?: string }) {
  return <CopyButtonClient text={text} label={label} />;
}
