"use client";

// Owner review queue. Owners publish, hide or reply; the customer's rating and words cannot be edited.
import { useEffect, useState } from "react";
import { useApp } from "./AppProvider";
import { ErrorNote } from "./Frame";
import { Stars } from "./sections";
import type { Review } from "@/lib/api";

export function ReviewModeration() {
  const { api } = useApp();
  const [reviews, setReviews] = useState<Review[]>([]);
  const [replies, setReplies] = useState<Record<string, string>>({});
  const [error, setError] = useState("");

  useEffect(() => {
    api.reviews().then((d) => setReviews(d.reviews)).catch((e: Error) => setError(e.message));
  }, [api]);

  async function update(r: Review, body: { status?: Review["status"]; reply?: string }) {
    setError("");
    try {
      const { review } = await api.moderateReview(r.id, body);
      setReviews((list) => list.map((x) => (x.id === r.id ? review : x)));
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const pending = reviews.filter((r) => r.status === "pending").length;
  return (
    <>
      <ErrorNote message={error} />
      <p className="muted">{pending ? `${pending} waiting for you to publish.` : "No reviews waiting."}</p>
      <ul className="list-plain">
        {reviews.map((r) => (
          <li key={r.id} className="card review">
            <p><Stars value={r.rating} /> <span className="tag">{r.status}</span> <span className="muted small">{r.authorName} · {r.serviceName}</span></p>
            <p>{r.text}</p>
            <div className="actions">
              {r.status !== "published" ? <button type="button" className="btn btn-small" onClick={() => update(r, { status: "published" })}>Publish</button> : null}
              {r.status !== "hidden" ? <button type="button" className="btn btn-small btn-ghost" onClick={() => update(r, { status: "hidden" })}>Hide</button> : null}
            </div>
            <label>Public reply
              <textarea rows={2} maxLength={400} value={replies[r.id] ?? r.reply ?? ""} onChange={(e) => setReplies({ ...replies, [r.id]: e.target.value })} />
            </label>
            <button type="button" className="link-btn" onClick={() => update(r, { reply: replies[r.id] ?? r.reply ?? "" })}>Save reply</button>
          </li>
        ))}
      </ul>
    </>
  );
}
