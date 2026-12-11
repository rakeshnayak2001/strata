"use client";

/**
 * Optional Supabase Auth. With NEXT_PUBLIC_SUPABASE_URL and
 * NEXT_PUBLIC_SUPABASE_ANON_KEY set, people can sign in (magic link or
 * GitHub) and get their own private collections; the API verifies the JWT.
 * Without them the app runs anonymously against the demo user, which is
 * all local development and the public demo need.
 */

import { createClient, type Session, type SupabaseClient } from "@supabase/supabase-js";
import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { setTokenGetter } from "@/lib/api";

const url = process.env.NEXT_PUBLIC_SUPABASE_URL;
const anonKey = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY;

let client: SupabaseClient | null = null;
function supabase(): SupabaseClient | null {
  if (!url || !anonKey) return null;
  client ??= createClient(url, anonKey);
  return client;
}

type AuthState = {
  enabled: boolean;
  session: Session | null;
  email: string | null;
  signInWithEmail: (email: string) => Promise<void>;
  signInWithGitHub: () => Promise<void>;
  signOut: () => Promise<void>;
};

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<Session | null>(null);

  useEffect(() => {
    const sb = supabase();
    if (!sb) return;
    setTokenGetter(async () => (await sb.auth.getSession()).data.session?.access_token ?? null);
    sb.auth.getSession().then(({ data }) => setSession(data.session));
    const { data } = sb.auth.onAuthStateChange((_event, next) => setSession(next));
    return () => data.subscription.unsubscribe();
  }, []);

  const value = useMemo<AuthState>(() => {
    const sb = supabase();
    const redirectTo = typeof window === "undefined" ? undefined : `${window.location.origin}/app`;
    return {
      enabled: sb !== null,
      session,
      email: session?.user.email ?? null,
      async signInWithEmail(email) {
        if (!sb) return;
        const { error } = await sb.auth.signInWithOtp({
          email,
          options: { emailRedirectTo: redirectTo },
        });
        if (error) throw error;
      },
      async signInWithGitHub() {
        if (!sb) return;
        const { error } = await sb.auth.signInWithOAuth({
          provider: "github",
          options: { redirectTo },
        });
        if (error) throw error;
      },
      async signOut() {
        await sb?.auth.signOut();
      },
    };
  }, [session]);

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside <AuthProvider>");
  return ctx;
}
