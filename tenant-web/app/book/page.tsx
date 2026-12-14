"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useApp } from "@/components/AppProvider";
import { ErrorNote, Page, inr } from "@/components/Frame";
import type { Booking, Service, Slot, Staff } from "@/lib/api";

const today = () => new Date().toISOString().slice(0, 10);
const timeLabel = (iso: string) => new Date(iso).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });

// Wizard: service → staff → date/slot → details → confirm. Payment step lands in M1/M2.
export default function BookPage() {
  const { config, api, session } = useApp();
  const [services, setServices] = useState<Service[]>([]);
  const [staff, setStaff] = useState<Staff[]>([]);
  const [slots, setSlots] = useState<Slot[]>([]);
  const [service, setService] = useState<Service | null>(null);
  const [person, setPerson] = useState<Staff | null>(null);
  const [date, setDate] = useState(today());
  const [slot, setSlot] = useState<Slot | null>(null);
  const [name, setName] = useState(session?.name || "");
  const [email, setEmail] = useState(session?.email || "");
  const [phone, setPhone] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState<Booking | null>(null);

  useEffect(() => {
    const wanted = new URLSearchParams(window.location.search).get("service");
    Promise.all([api.services(), api.staff()])
      .then(([svc, st]) => {
        setServices(svc);
        setStaff(st);
        if (wanted) setService(svc.find((s) => s.id === wanted) || null);
      })
      .catch((e: Error) => setError(e.message));
  }, [api]);

  useEffect(() => {
    if (!service || !person) return;
    setSlot(null);
    api.slots(date, person.id, service.id).then(setSlots).catch((e: Error) => setError(e.message));
  }, [api, service, person, date]);

  async function confirm(e: React.FormEvent) {
    e.preventDefault();
    if (!service || !person || !slot) return;
    if (!name.trim() || !/^\S+@\S+\.\S+$/.test(email)) {
      setError("Enter your name and a valid email.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const booking = await api.createBooking({
        serviceId: service.id,
        serviceName: service.name,
        stylistId: person.id,
        stylistName: person.name,
        start: slot.start,
        customer: name.trim(),
        customerEmail: email.trim().toLowerCase(),
        phone: phone.trim(),
        amount: service.price || 0,
      });
      setDone(booking);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (done) {
    return (
      <Page title={`${config.labels.bookingSingular} requested`}>
        <p>{done.serviceName} with {done.stylistName} on {new Date(done.start).toLocaleString("en-IN")}.</p>
        <p>Reference {done.id}. Payment is collected at the venue.</p>
        <Link href={session ? "/account/" : "/auth/"} className="btn">{session ? "View my bookings" : "Sign in to manage it"}</Link>
      </Page>
    );
  }

  return (
    <Page title={`Book ${config.labels.bookingSingular.toLowerCase()}`} module="booking">
      <ErrorNote message={error} />
      <ol className="steps">
        <li>
          <h2>1. Choose from our {config.labels.catalogTitle.toLowerCase()}</h2>
          <div className="choices">
            {services.map((s) => (
              <button key={s.id} type="button" aria-pressed={service?.id === s.id} className="choice" onClick={() => setService(s)}>
                {s.name} <span className="muted">{inr(s.price)}</span>
              </button>
            ))}
          </div>
        </li>
        {service ? (
          <li>
            <h2>2. Choose a {config.labels.staffSingular.toLowerCase()}</h2>
            <div className="choices">
              {staff.map((p) => (
                <button key={p.id} type="button" aria-pressed={person?.id === p.id} className="choice" onClick={() => setPerson(p)}>
                  {p.name}
                </button>
              ))}
            </div>
          </li>
        ) : null}
        {service && person ? (
          <li>
            <h2>3. Pick a time</h2>
            <label>
              Date <input type="date" min={today()} value={date} onChange={(e) => setDate(e.target.value)} />
            </label>
            <div className="choices">
              {slots.length ? (
                slots.map((s) => (
                  <button key={s.start} type="button" aria-pressed={slot?.start === s.start} className="choice" onClick={() => setSlot(s)}>
                    {timeLabel(s.start)}
                  </button>
                ))
              ) : (
                <p className="muted">No free slots on this day.</p>
              )}
            </div>
          </li>
        ) : null}
        {slot ? (
          <li>
            <h2>4. Your details</h2>
            <form className="form" onSubmit={confirm}>
              <label>Name <input required value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" /></label>
              <label>Email <input required type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" /></label>
              <label>Phone <input type="tel" value={phone} onChange={(e) => setPhone(e.target.value)} autoComplete="tel" /></label>
              <button type="submit" className="btn" disabled={busy}>{busy ? "Booking…" : `Confirm · ${inr(service?.price)}`}</button>
            </form>
          </li>
        ) : null}
      </ol>
    </Page>
  );
}
