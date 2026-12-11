"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState, type ReactNode } from "react";

import { ApiStatus } from "@/components/ui/api-status";
import { useAuth } from "@/lib/auth";
import { CollectionProvider, useCollection } from "@/lib/collection";
import { cx } from "@/lib/format";

const NAV = [
  { href: "/app", label: "Workspace", hint: "Collections & documents" },
  { href: "/app/chat", label: "Chat", hint: "Ask the agent" },
  { href: "/app/explore", label: "Explore", hint: "Vector space" },
  { href: "/app/evals", label: "Evals", hint: "Benchmarks & runs" },
  { href: "/app/traces", label: "Traces", hint: "Every request" },
  { href: "/app/connect", label: "Connect", hint: "MCP & API keys" },
];

function CollectionPicker() {
  const { collections, current, select, loading } = useCollection();
  if (loading) return <div className="bg-line h-9 animate-pulse rounded-xl" />;
  if (!collections.length) return <p className="text-muted text-xs">No collections yet.</p>;
  return (
    <label className="flex flex-col gap-1.5">
      <span className="text-muted font-mono text-[10px] tracking-[0.2em] uppercase">
        Collection
      </span>
      <select
        value={current?.id ?? ""}
        onChange={(e) => select(e.target.value)}
        className="border-line bg-ink focus:border-amber w-full rounded-xl border px-3 py-2 text-sm outline-none"
      >
        {collections.map((c) => (
          <option key={c.id} value={c.id}>
            {c.name}
          </option>
        ))}
      </select>
    </label>
  );
}

function AuthBox() {
  const auth = useAuth();
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!auth.enabled) {
    return (
      <p className="text-muted text-xs leading-relaxed">
        Demo mode: anyone can query the public collection. Sign-in appears when Supabase is
        configured.
      </p>
    );
  }
  if (auth.session) {
    return (
      <div className="flex items-center justify-between gap-2 text-xs">
        <span className="text-muted truncate">{auth.email}</span>
        <button className="text-muted hover:text-paper" onClick={() => void auth.signOut()}>
          Sign out
        </button>
      </div>
    );
  }
  return (
    <form
      className="flex flex-col gap-2"
      onSubmit={async (e) => {
        e.preventDefault();
        setError(null);
        try {
          await auth.signInWithEmail(email);
          setSent(true);
        } catch (err) {
          setError(err instanceof Error ? err.message : "Sign-in failed");
        }
      }}
    >
      <p className="text-muted text-xs">Sign in to create private collections.</p>
      {sent ? (
        <p className="text-amber text-xs">Check your inbox for a sign-in link.</p>
      ) : (
        <>
          <input
            type="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="you@example.com"
            className="border-line bg-ink focus:border-amber rounded-xl border px-3 py-2 text-xs outline-none"
          />
          <div className="flex gap-2">
            <button type="submit" className="bg-amber text-ink flex-1 rounded-full py-1.5 text-xs">
              Email link
            </button>
            <button
              type="button"
              onClick={() => void auth.signInWithGitHub()}
              className="border-line flex-1 rounded-full border py-1.5 text-xs"
            >
              GitHub
            </button>
          </div>
        </>
      )}
      {error && <p className="text-xs text-red-300">{error}</p>}
    </form>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const [open, setOpen] = useState(false);

  return (
    <CollectionProvider>
      <div className="flex min-h-dvh">
        <aside
          className={cx(
            "border-line bg-ink fixed inset-y-0 left-0 z-40 flex w-64 flex-col gap-6 border-r px-5 py-6 transition-transform md:translate-x-0",
            open ? "translate-x-0" : "-translate-x-full",
          )}
        >
          <Link href="/" className="font-serif text-3xl leading-none">
            Strata<span className="text-amber">.</span>
          </Link>
          <CollectionPicker />
          <nav className="flex flex-col gap-1">
            {NAV.map((item) => {
              const active =
                item.href === "/app" ? pathname === "/app" : pathname.startsWith(item.href);
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  onClick={() => setOpen(false)}
                  className={cx(
                    "group rounded-xl px-3 py-2 transition-colors",
                    active ? "bg-ink-soft text-paper" : "text-muted hover:text-paper",
                  )}
                >
                  <span className="flex items-center gap-2 text-sm">
                    <span
                      className={cx("size-1.5 rounded-full", active ? "bg-amber" : "bg-line")}
                    />
                    {item.label}
                  </span>
                  <span className="text-muted block pl-3.5 text-[11px]">{item.hint}</span>
                </Link>
              );
            })}
          </nav>
          <div className="mt-auto flex flex-col gap-4">
            <AuthBox />
            <ApiStatus />
          </div>
        </aside>
        {open && (
          <button
            aria-label="Close menu"
            className="fixed inset-0 z-30 bg-black/60 md:hidden"
            onClick={() => setOpen(false)}
          />
        )}
        <div className="flex min-w-0 flex-1 flex-col md:pl-64">
          <div className="border-line flex items-center justify-between border-b px-5 py-3 md:hidden">
            <span className="font-serif text-2xl">
              Strata<span className="text-amber">.</span>
            </span>
            <button onClick={() => setOpen(true)} className="text-muted text-sm">
              Menu
            </button>
          </div>
          <main className="mx-auto w-full max-w-7xl flex-1 px-5 py-8 md:px-10 md:py-12">
            {children}
          </main>
        </div>
      </div>
    </CollectionProvider>
  );
}
