"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState, type ReactNode } from "react";

import { Column } from "@/components/app/column";
import { Button, Input, Select } from "@/components/ui/primitives";
import { apiFetch, type Health } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { CollectionProvider, useCollection } from "@/lib/collection";
import { cx } from "@/lib/format";
import { LayersProvider } from "@/lib/layers-context";

const NAV = [
  { href: "/app/chat", label: "Ask" },
  { href: "/app/explore", label: "Explore" },
  { href: "/app", label: "Documents" },
  { href: "/app/evals", label: "Evals" },
  { href: "/app/traces", label: "Traces" },
  { href: "/app/connect", label: "Connect" },
];

function CollectionPicker() {
  const { collections, current, select } = useCollection();
  if (!current) return null;
  if (collections.length === 1)
    return <span className="text-soft truncate text-[15px]">{current.name}</span>;
  return (
    <Select
      aria-label="Collection"
      className="w-44 md:w-56"
      value={current.id}
      onChange={(e) => select(e.target.value)}
    >
      {collections.map((c) => (
        <option key={c.id} value={c.id}>
          {c.name}
        </option>
      ))}
    </Select>
  );
}

/** Shown only where sign-in exists. The public demo needs none. */
function Account() {
  const auth = useAuth();
  const [open, setOpen] = useState(false);
  const [email, setEmail] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  if (!auth.enabled) return null;
  if (auth.session)
    return (
      <Button variant="ghost" title={auth.email ?? undefined} onClick={() => void auth.signOut()}>
        Sign out
      </Button>
    );
  return (
    <div className="relative">
      <Button aria-expanded={open} onClick={() => setOpen(!open)}>
        Sign in
      </Button>
      {open && (
        <form
          className="bg-ground border-ink absolute top-12 right-0 z-50 flex w-72 flex-col gap-3 rounded-lg border p-4"
          onSubmit={async (e) => {
            e.preventDefault();
            try {
              await auth.signInWithEmail(email);
              setMessage("Check your inbox for a sign-in link.");
            } catch (err) {
              setMessage(err instanceof Error ? err.message : "Sign-in failed. Try again.");
            }
          }}
        >
          <p className="text-soft text-sm">Sign in to add your own documents.</p>
          <Input
            type="email"
            required
            aria-label="Email"
            placeholder="you@example.com"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />
          <Button type="submit" variant="primary">
            Email me a link
          </Button>
          <Button type="button" onClick={() => void auth.signInWithGitHub()}>
            Continue with GitHub
          </Button>
          {message && (
            <p role="status" className="text-sm">
              {message}
            </p>
          )}
        </form>
      )}
    </div>
  );
}

function Outage() {
  const health = useQuery({
    queryKey: ["health"],
    queryFn: () => apiFetch<Health>("/healthz"),
    refetchInterval: (q) => (q.state.status === "error" ? 10_000 : false),
  });
  if (!health.error) return null;
  return (
    <p role="alert" className="bg-fail px-5 py-2 text-[15px] text-white">
      The server isn&rsquo;t answering. Trying again every 10 seconds.
    </p>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname().replace(/(.)\/$/, "$1");
  return (
    <CollectionProvider>
      <LayersProvider>
        <div>
          <aside className="border-ink fixed top-16 bottom-0 left-0 z-20 hidden w-14 border-r md:block">
            <Column />
          </aside>
          <header className="bg-ground border-line sticky top-0 z-30 border-b">
            <div className="md:hidden">
              <Column />
            </div>
            <div className="flex flex-wrap items-center gap-x-8 px-5 md:h-16 md:flex-nowrap md:px-5">
              <Link
                href="/"
                className="font-sign py-3 text-2xl leading-none font-extrabold tracking-tight"
              >
                Strata
              </Link>
              <div className="ml-auto flex items-center gap-3 md:order-last">
                <CollectionPicker />
                <Account />
              </div>
              <nav
                aria-label="Main"
                className="-mx-5 flex w-[calc(100%+2.5rem)] [scrollbar-width:none] justify-between overflow-x-auto px-3 md:mx-0 md:h-full md:w-auto md:gap-1 md:px-0"
              >
                {NAV.map((item) => {
                  const active =
                    item.href === "/app" ? pathname === "/app" : pathname.startsWith(item.href);
                  return (
                    <Link
                      key={item.href}
                      href={item.href}
                      aria-current={active ? "page" : undefined}
                      className={cx(
                        "flex items-center border-b-[3px] px-2 py-2.5 text-sm font-semibold transition-colors md:px-2.5 md:pt-3 md:text-[15px]",
                        active ? "border-ink" : "text-soft hover:text-ink border-transparent",
                      )}
                    >
                      {item.label}
                    </Link>
                  );
                })}
              </nav>
            </div>
            <Outage />
          </header>
          <main className="md:pl-14">{children}</main>
        </div>
      </LayersProvider>
    </CollectionProvider>
  );
}

/** Page margins for screens that read top to bottom. Leaves room for the column's flags. */
export function Page({ children }: { children: ReactNode }) {
  return <div className="mx-auto max-w-[1240px] px-5 py-8 md:px-8 md:py-10">{children}</div>;
}
