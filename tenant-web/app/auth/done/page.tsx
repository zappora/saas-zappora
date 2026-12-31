"use client";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { useApp } from "@/components/AppProvider";
import { ErrorNote, Page } from "@/components/Frame";
import { redeemGoogleLogin, safeReturnPath } from "@/lib/googleLogin";
import { isStaff } from "@/lib/session";

// Landing page after Google: trades the one-time code in the URL for a session bound to this app.
export default function GoogleDonePage() {
  const { api, signIn } = useApp();
  const router = useRouter();
  const [error, setError] = useState("");
  const started = useRef(false);

  useEffect(() => {
    if (started.current) return; // React strict mode runs effects twice; the code works once
    started.current = true;
    const ticket = new URLSearchParams(window.location.search).get("ticket") || "";
    window.history.replaceState({}, "", window.location.pathname);
    if (!ticket) {
      setError("This sign-in link is not valid. Please try again.");
      return;
    }
    redeemGoogleLogin(api, ticket)
      .then((res) => {
        const session = {
          accessToken: res.accessToken, email: res.email, name: res.name, role: res.role,
          userRef: res.userRef, provider: res.provider,
        };
        signIn(session);
        router.replace(safeReturnPath(res.returnPath) || (isStaff(session) ? "/admin/" : "/account/"));
      })
      .catch((err: Error) => setError(err.message));
  }, [api, signIn, router]);

  return (
    <Page title="Signing you in">
      <ErrorNote message={error} />
      {error ? <p><a href="/auth/">Back to sign in</a></p> : <p aria-busy="true">One moment…</p>}
    </Page>
  );
}
