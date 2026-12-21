"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";

import { AuthProvider, useAuth } from "@/lib/auth";

export function Providers({ children }: { children: ReactNode }) {
  return (
    <AuthProvider>
      <IdentityScope>{children}</IdentityScope>
    </AuthProvider>
  );
}

function IdentityScope({ children }: { children: ReactNode }) {
  const { session } = useAuth();
  return <QueryScope key={session?.user.id ?? "guest"}>{children}</QueryScope>;
}

function QueryScope({ children }: { children: ReactNode }) {
  const [client] = useState(
    () =>
      new QueryClient({
        defaultOptions: { queries: { staleTime: 15_000, retry: 1, refetchOnWindowFocus: false } },
      }),
  );
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}
