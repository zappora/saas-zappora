"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useApp } from "@/components/AppProvider";
import { ErrorNote, Page, inr } from "@/components/Frame";
import { RequireAuth } from "@/components/RequireAuth";
import type { Booking } from "@/lib/api";
import { hasModule } from "@/lib/config";

function ReviewForm({ booking, onDone }: { booking: Booking; onDone: () => void }) {
  const { api, session } = useApp();
  const [rating, setRating] = useState(5);
  const [text, setText] = useState("");
  const [name, setName] = useState((session?.name || "").split(" ")[0]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api.createReview({ bookingId: booking.id, rating, text: text.trim(), authorName: name.trim() });
      onDone();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="form review-form" onSubmit={submit}>
      <ErrorNote message={error} />
      <fieldset className="wide rating-input">
        <legend>Your rating</legend>
        {[1, 2, 3, 4, 5].map((n) => (
          <label key={n}>
            <input type="radio" name={`rating-${booking.id}`} value={n} checked={rating === n} onChange={() => setRating(n)} />
            {n}★
          </label>
        ))}
      </fieldset>
      <label className="wide">Your review
        <textarea required minLength={10} maxLength={600} rows={3} value={text} onChange={(e) => setText(e.target.value)} />
      </label>
      <label>Name shown <input maxLength={40} value={name} onChange={(e) => setName(e.target.value)} /></label>
      <button type="submit" className="btn" disabled={busy}>{busy ? "Sending…" : "Submit review"}</button>
    </form>
  );
}

function MyBookings() {
  const { api, config } = useApp();
  const [bookings, setBookings] = useState<Booking[] | null>(null);
  const [reviewed, setReviewed] = useState<string[]>([]);
  const [open, setOpen] = useState("");
  const [thanks, setThanks] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    api.bookings().then(setBookings).catch((e: Error) => setError(e.message));
    if (hasModule(config, "reviews")) api.myReviewedBookings().then(setReviewed).catch(() => setReviewed([]));
  }, [api, config]);

  const canReview = (b: Booking) =>
    hasModule(config, "reviews") && b.status !== "cancelled" && new Date(b.start) < new Date() && !reviewed.includes(b.id);

  return (
    <section className="section">
      <h2>My {config.labels.bookingSingular.toLowerCase()}s</h2>
      <ErrorNote message={error} />
      {thanks ? <p className="success" role="status">{thanks}</p> : null}
      {bookings && !bookings.length ? <p className="muted">No bookings yet. <Link href="/book/">Book now</Link></p> : null}
      <ul className="list">
        {(bookings || []).map((b) => (
          <li key={b.id}>
            <strong>{b.serviceName}</strong> · {new Date(b.start).toLocaleString("en-IN")}
            {b.stylistName ? ` · ${b.stylistName}` : ""} · {inr(b.amount)} · <span className="tag">{b.status}</span>
            {canReview(b) && open !== b.id ? (
              <> · <button type="button" className="link-btn" onClick={() => setOpen(b.id)}>Write a review</button></>
            ) : null}
            {open === b.id ? (
              <ReviewForm booking={b} onDone={() => { setReviewed([...reviewed, b.id]); setOpen(""); setThanks("Thanks! Your review will appear once the business publishes it."); }} />
            ) : null}
          </li>
        ))}
      </ul>
    </section>
  );
}

function Profile() {
  const { api, session } = useApp();
  const [name, setName] = useState(session?.name || "");
  const [phone, setPhone] = useState("");
  const [status, setStatus] = useState("");

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setStatus("");
    try {
      await api.updateProfile({ name: name.trim(), phone: phone.trim() });
      setStatus("Profile saved.");
    } catch (err) {
      setStatus((err as Error).message);
    }
  }

  return (
    <section className="section">
      <h2>Profile</h2>
      <form className="form narrow" onSubmit={save}>
        <label>Name <input value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" /></label>
        <label>Email <input value={session?.email || ""} readOnly /></label>
        <label>Phone <input type="tel" value={phone} onChange={(e) => setPhone(e.target.value)} autoComplete="tel" /></label>
        <button type="submit" className="btn">Save</button>
        {status ? <p role="status">{status}</p> : null}
      </form>
    </section>
  );
}

export default function AccountPage() {
  return (
    <Page title="My account">
      <RequireAuth>
        <MyBookings />
        <Profile />
      </RequireAuth>
    </Page>
  );
}
