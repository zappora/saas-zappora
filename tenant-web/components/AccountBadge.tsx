"use client";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { useApp } from "./AppProvider";
import { buildAccountMenu, initials } from "@/lib/accountMenu";
import { roleLabel } from "@/lib/config";

// Round account badge for the header. Signed out: a Sign in button. Signed in: an avatar that opens a menu with
// name, email, role, user ID, the links from buildAccountMenu() and Sign out. Reusable for every domain.
export function AccountBadge() {
  const { config, session, signOut } = useApp();
  const [open, setOpen] = useState(false);
  const [copied, setCopied] = useState(false);
  const root = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onPointer = (e: MouseEvent) => {
      if (root.current && !root.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  if (!session) return <Link href="/auth/" className="btn btn-small btn-ghost">Sign in</Link>;

  const label = session.name || session.email;
  const copyId = () => {
    if (!session.userRef || !navigator.clipboard) return;
    void navigator.clipboard.writeText(session.userRef).then(() => {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    });
  };

  return (
    <div className="account" ref={root}>
      <button
        type="button"
        className="account-trigger"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={`Account menu for ${label}`}
        onClick={() => setOpen(!open)}
      >
        <span className="account-avatar" aria-hidden="true">{initials(session)}</span>
        <span className="account-name">{label.split(/\s+/)[0]}</span>
      </button>
      {open ? (
        <div className="account-menu" role="menu" aria-label="Account">
          <div className="account-head">
            <span className="account-avatar account-avatar-lg" aria-hidden="true">{initials(session)}</span>
            <div>
              <strong>{session.name || "Your account"}</strong>
              <span className="muted small">{session.email}</span>
              <span className="tag">{roleLabel(config, session.role)}</span>
            </div>
          </div>
          {session.userRef ? (
            <p className="account-id small">
              User ID <code>{session.userRef}</code>
              <button type="button" className="link-btn" onClick={copyId}>{copied ? "Copied" : "Copy"}</button>
            </p>
          ) : null}
          <ul>
            {buildAccountMenu(config, session).map((item) => (
              <li key={item.href + item.label} role="none">
                <Link href={item.href} role="menuitem" onClick={() => setOpen(false)}>{item.label}</Link>
              </li>
            ))}
          </ul>
          <button type="button" role="menuitem" className="account-signout" onClick={() => { setOpen(false); signOut(); }}>
            Sign out
          </button>
        </div>
      ) : null}
    </div>
  );
}
