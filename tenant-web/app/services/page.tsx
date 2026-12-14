"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useApp } from "@/components/AppProvider";
import { ErrorNote, Page, inr } from "@/components/Frame";
import type { Service } from "@/lib/api";
import { hasModule } from "@/lib/config";

export default function ServicesPage() {
  const { api, config } = useApp();
  const [services, setServices] = useState<Service[] | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    api.services().then(setServices).catch((e: Error) => setError(e.message));
  }, [api]);

  return (
    <Page title={config.labels.catalogTitle} module="services">
      <ErrorNote message={error} />
      {services === null && !error ? <p aria-busy="true">Loading…</p> : null}
      <ul className="grid">
        {(services || []).map((s) => (
          <li key={s.id} className="card">
            <h3>{s.name}</h3>
            <p className="muted">{[s.category, s.durationMin ? `${s.durationMin} min` : ""].filter(Boolean).join(" · ")}</p>
            <p className="price">{inr(s.price)}</p>
            {hasModule(config, "booking") ? (
              <Link href={`/book/?service=${encodeURIComponent(s.id)}`} className="btn btn-small">Book</Link>
            ) : null}
          </li>
        ))}
      </ul>
    </Page>
  );
}
