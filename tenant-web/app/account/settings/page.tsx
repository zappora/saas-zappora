"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { useApp } from "@/components/AppProvider";
import { ErrorNote, Page } from "@/components/Frame";
import { RequireAuth } from "@/components/RequireAuth";
import { roleLabel } from "@/lib/config";
import { isStaff } from "@/lib/session";

function AccountDetails() {
  const { config, session } = useApp();
  if (!session) return null;
  return (
    <section className="section">
      <h2>Your account</h2>
      <dl className="facts">
        <div><dt>Name</dt><dd>{session.name || "—"}</dd></div>
        <div><dt>Email</dt><dd>{session.email}</dd></div>
        <div><dt>Role</dt><dd>{roleLabel(config, session.role)}</dd></div>
        {session.userRef ? <div><dt>User ID</dt><dd><code>{session.userRef}</code></dd></div> : null}
        <div><dt>Signed in with</dt><dd>{session.provider === "google" || !session.provider ? "Google" : session.provider}</dd></div>
      </dl>
      <p><Link href="/account/">Edit your name and phone</Link></p>
    </section>
  );
}

function SignOut() {
  const { signOut } = useApp();
  const router = useRouter();
  return (
    <section className="section">
      <h2>Sign out</h2>
      <p className="muted">You will need to sign in with Google again on this device.</p>
      <button type="button" className="btn btn-ghost" onClick={() => { signOut(); router.push("/"); }}>Sign out</button>
    </section>
  );
}

function DeleteAccount() {
  const { api, session, signOut } = useApp();
  const router = useRouter();
  const [sure, setSure] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // Owners and staff manage their access from the dashboard; only customers can delete here.
  if (!session || isStaff(session)) return null;

  async function remove() {
    setBusy(true);
    setError("");
    try {
      await api.deleteAccount();
      signOut();
      router.push("/");
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  }

  return (
    <section className="section">
      <h2>Delete account</h2>
      <p className="muted">Your profile is anonymised and you are signed out. Past bookings stay with the business for their records.</p>
      <ErrorNote message={error} />
      <label><input type="checkbox" checked={sure} onChange={(e) => setSure(e.target.checked)} /> I understand this cannot be undone</label>
      <p><button type="button" className="btn btn-ghost" disabled={!sure || busy} onClick={remove}>{busy ? "Please wait…" : "Delete my account"}</button></p>
    </section>
  );
}

export default function SettingsPage() {
  return (
    <Page title="Settings" module="account">
      <RequireAuth>
        <AccountDetails />
        <SignOut />
        <DeleteAccount />
      </RequireAuth>
    </Page>
  );
}
