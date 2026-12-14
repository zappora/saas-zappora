"use client";

import { useEffect, useState } from "react";
import { useApp } from "@/components/AppProvider";
import { ErrorNote, Page, inr } from "@/components/Frame";
import { RequireAuth } from "@/components/RequireAuth";
import { ReviewModeration } from "@/components/ReviewModeration";
import { WebsiteEditor } from "@/components/WebsiteEditor";
import type { Booking, Customer } from "@/lib/api";
import { hasModule, roleLabel, type ModuleId } from "@/lib/config";

type Tab = { id: ModuleId; label: string; ownerOnly: boolean };

function AdminBody() {
  const { api, config, session } = useApp();
  const role = (session?.role || "").toLowerCase();
  const isOwner = role === "admin" || role === "owner";
  const tabs: Tab[] = (
    [
      { id: "admin_bookings", label: `${config.labels.bookingSingular}s`, ownerOnly: false },
      { id: "admin_customers", label: "Customers", ownerOnly: true },
      { id: "admin_analytics", label: "Analytics", ownerOnly: true },
      { id: "admin_reviews", label: "Reviews", ownerOnly: true },
      { id: "admin_website", label: "Website", ownerOnly: true },
    ] as Tab[]
  ).filter((t) => hasModule(config, t.id) && (isOwner || !t.ownerOnly));
  const [tab, setTab] = useState<ModuleId | undefined>(tabs[0]?.id);
  const [bookings, setBookings] = useState<Booking[]>([]);
  const [customers, setCustomers] = useState<Customer[]>([]);
  const [analytics, setAnalytics] = useState<Record<string, unknown> | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    setError("");
    const fail = (e: Error) => setError(e.message);
    if (tab === "admin_bookings") api.bookings().then(setBookings).catch(fail);
    if (tab === "admin_customers") api.customers().then(setCustomers).catch(fail);
    if (tab === "admin_analytics") api.analytics().then(setAnalytics).catch(fail);
  }, [api, tab]);

  return (
    <>
      <p className="muted">Signed in as {roleLabel(config, role)}</p>
      <div role="tablist" className="tabs">
        {tabs.map((t) => (
          <button key={t.id} role="tab" type="button" aria-selected={tab === t.id} onClick={() => setTab(t.id)}>{t.label}</button>
        ))}
      </div>
      <ErrorNote message={error} />
      {tab === "admin_bookings" ? (
        <table className="table">
          <thead><tr><th>When</th><th>Service</th><th>Customer</th><th>{config.labels.staffSingular}</th><th>Amount</th><th>Status</th></tr></thead>
          <tbody>
            {bookings.map((b) => (
              <tr key={b.id}>
                <td>{new Date(b.start).toLocaleString("en-IN")}</td><td>{b.serviceName}</td>
                <td>{b.customer || b.customerEmail}</td><td>{b.stylistName}</td><td>{inr(b.amount)}</td><td>{b.status}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
      {tab === "admin_customers" ? (
        <table className="table">
          <thead><tr><th>Name</th><th>Email</th><th>Phone</th></tr></thead>
          <tbody>{customers.map((c) => <tr key={c.id}><td>{c.name}</td><td>{c.email}</td><td>{c.phone}</td></tr>)}</tbody>
        </table>
      ) : null}
      {tab === "admin_analytics" && analytics ? (
        <dl className="stats">
          {Object.entries(analytics)
            .filter(([, v]) => typeof v === "number" || typeof v === "string")
            .map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{String(v)}</dd></div>)}
        </dl>
      ) : null}
      {tab === "admin_reviews" ? <ReviewModeration /> : null}
      {tab === "admin_website" ? <WebsiteEditor /> : null}
    </>
  );
}

export default function AdminPage() {
  return (
    <Page title="Dashboard">
      <RequireAuth staff>
        <AdminBody />
      </RequireAuth>
    </Page>
  );
}
