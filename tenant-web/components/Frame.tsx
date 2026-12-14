"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { useApp } from "./AppProvider";
import { hasModule, type ModuleId } from "@/lib/config";
import { isStaff } from "@/lib/session";

export function Header() {
  const { config, session, signOut } = useApp();
  const logo = config.media?.logoUrl;
  return (
    <header className="site-header">
      <div className="container header-row">
        <Link href="/" className="brand">
          {logo ? <img src={logo} alt="" className="logo" /> : null}
          <span>{config.appName}</span>
        </Link>
        <nav aria-label="Main">
          {hasModule(config, "services") ? <Link href="/services/">{config.labels.catalogTitle}</Link> : null}
          {hasModule(config, "packages") ? <Link href="/packages/">{config.labels.packagesTitle.split(" ")[0]}</Link> : null}
          {hasModule(config, "booking") ? (
            <Link href="/book/" className="btn btn-small">Book {config.labels.bookingSingular.toLowerCase()}</Link>
          ) : null}
        </nav>
        {session ? (
          <div className="badge" aria-label="Account">
            <Link href={isStaff(session) ? "/admin/" : "/account/"}>{session.name || session.email}</Link>
            <button type="button" className="link-btn" onClick={signOut}>Sign out</button>
          </div>
        ) : (
          <Link href="/auth/" className="link-btn">Sign in</Link>
        )}
      </div>
    </header>
  );
}

export function Footer() {
  const { config } = useApp();
  const b = config.business;
  return (
    <footer className="site-footer" id="contact">
      <div className="container footer-grid">
        <div>
          <p className="brand-small">{config.appName}</p>
          {config.copy.tagline ? <p className="muted">{config.copy.tagline}</p> : null}
        </div>
        <div>
          {b.address ? <p>{b.address}</p> : null}
          <p>
            {b.phone ? <a href={`tel:${b.phone}`}>{b.phone}</a> : null}
            {b.whatsapp ? <> · <a href={`https://wa.me/${b.whatsapp.replace(/\D/g, "")}`}>WhatsApp</a></> : null}
            {b.email ? <> · <a href={`mailto:${b.email}`}>{b.email}</a></> : null}
          </p>
        </div>
        <p className="muted small">Prices in ₹, inclusive of GST where applicable. Payments secured by Razorpay.</p>
      </div>
    </footer>
  );
}

export function Page({ title, module, children }: { title?: string; module?: ModuleId; children: ReactNode }) {
  const { config } = useApp();
  const off = module && !hasModule(config, module);
  return (
    <>
      <Header />
      <main className="container page" id="main">
        {title ? <h1>{title}</h1> : null}
        {off ? <p className="notice">This feature is not available for {config.appName} yet.</p> : children}
      </main>
      <Footer />
    </>
  );
}

export function ErrorNote({ message }: { message: string }) {
  return message ? <p className="error" role="alert">{message}</p> : null;
}

export function inr(amount?: number): string {
  return typeof amount === "number" ? `₹${amount.toLocaleString("en-IN")}` : "—";
}
