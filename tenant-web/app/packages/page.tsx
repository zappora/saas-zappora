"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useApp } from "@/components/AppProvider";
import { ErrorNote, Page, inr } from "@/components/Frame";
import type { Package } from "@/lib/api";
import { payWithRazorpay } from "@/lib/razorpay";

export default function PackagesPage() {
  const { config, api, session } = useApp();
  const [packages, setPackages] = useState<Package[]>([]);
  const [busyId, setBusyId] = useState("");
  const [error, setError] = useState("");
  const [paid, setPaid] = useState("");

  useEffect(() => {
    api.packages().then(setPackages).catch((e: Error) => setError(e.message));
  }, [api]);

  async function buy(p: Package) {
    setError("");
    setBusyId(p.id);
    try {
      const result = await payWithRazorpay(api, {
        keyId: config.payments.razorpayKeyId,
        amountRupees: p.price,
        description: p.name,
        appName: config.appName,
        email: session?.email || "",
        notes: { packageId: p.id, planId: p.planId || "" },
      });
      setPaid(`${p.name} is active. Payment reference ${result.paymentId}.`);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusyId("");
    }
  }

  return (
    <Page title={config.labels.packagesTitle} module="packages">
      <ErrorNote message={error} />
      {paid ? <p className="success" role="status">{paid}</p> : null}
      <ul className="grid">
        {packages.map((p) => (
          <li key={p.id} className={`card${p.popular ? " card-popular" : ""}`}>
            {p.popular ? <span className="tag">Most popular</span> : null}
            <h3>{p.name}</h3>
            <p className="price">{p.price ? inr(p.price) : "Free"}<span className="muted">{p.periodLabel}</span></p>
            <ul className="features">{(p.features || []).map((f) => <li key={f}>{f}</li>)}</ul>
            {session ? (
              <button type="button" className="btn" disabled={!!busyId || !p.price} onClick={() => buy(p)}>
                {busyId === p.id ? "Opening payment…" : p.price ? "Buy now" : "Included"}
              </button>
            ) : (
              <Link href="/auth/?next=/packages/" className="btn">Sign in to buy</Link>
            )}
          </li>
        ))}
      </ul>
    </Page>
  );
}
