"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { useApp } from "@/components/AppProvider";
import { ErrorNote, Page } from "@/components/Frame";
import { safeReturnPath, startGoogleLogin } from "@/lib/googleLogin";
import { isStaff } from "@/lib/session";

// Public sign-up creates customer accounts only (enforced server-side in tenant_runtime.api.signup).
// Google/Apple OAuth stays on the existing platform callback flow; wiring it here is M1 scope.
export default function AuthPage() {
  const { api, signIn, config } = useApp();
  const router = useRouter();
  const [mode, setMode] = useState<"signin" | "signup">("signin");
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const showGoogle = config.auth.providers.includes("google");
  const showPassword = config.auth.emailLogin;

  async function google() {
    setBusy(true);
    setError("");
    try {
      await startGoogleLogin(api, safeReturnPath(new URLSearchParams(window.location.search).get("next")));
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      if (mode === "signup") await api.signup(name.trim(), email.trim(), password);
      const res = await api.signin(email.trim(), password);
      if (!res.accessToken) throw new Error("Sign-in failed. Please try again.");
      const session = { accessToken: res.accessToken, email: res.email, name: res.name, role: res.role };
      signIn(session);
      const next = new URLSearchParams(window.location.search).get("next");
      // Only same-site relative paths, to avoid an open redirect.
      const safeNext = next && next.startsWith("/") && !next.startsWith("//") ? next : "";
      router.push(safeNext || (isStaff(session) ? "/admin/" : "/account/"));
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Page title={showPassword ? (mode === "signin" ? "Sign in" : "Create your account") : "Sign in or create your account"}>
      <ErrorNote message={error} />
      {showGoogle ? (
        <button type="button" className="btn" disabled={busy} onClick={google}>
          {busy ? "Please wait…" : "Continue with Google"}
        </button>
      ) : null}
      {showPassword ? (
      <>
      <form className="form narrow" onSubmit={submit}>
        {mode === "signup" ? (
          <label>Name <input required value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" /></label>
        ) : null}
        <label>Email <input required type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" /></label>
        <label>
          Password
          <input required type="password" minLength={8} value={password} onChange={(e) => setPassword(e.target.value)}
            autoComplete={mode === "signin" ? "current-password" : "new-password"} />
        </label>
        <button type="submit" className="btn" disabled={busy}>{busy ? "Please wait…" : mode === "signin" ? "Sign in" : "Create account"}</button>
      </form>
      <p>
        {mode === "signin" ? "New here? " : "Already have an account? "}
        <button type="button" className="link-btn" onClick={() => setMode(mode === "signin" ? "signup" : "signin")}>
          {mode === "signin" ? "Create an account" : "Sign in"}
        </button>
      </p>
      </>
      ) : null}
    </Page>
  );
}
