"use client";

// Reusable home sections shared by every domain. Each returns null when the tenant has no real data for it,
// so a site never shows placeholder reviews, fake stats or empty blocks.
import Link from "next/link";
import type { ComponentType } from "react";
import { useApp } from "./AppProvider";
import { inr } from "./Frame";
import type { Package, ReviewList, Service, Staff } from "@/lib/api";
import { hasModule, type Section } from "@/lib/config";

export type HomeData = { services: Service[]; packages: Package[]; staff: Staff[]; reviews: ReviewList | null };

export function Stars({ value }: { value: number }) {
  const full = Math.round(value);
  return <span className="stars" aria-label={`${value} out of 5`}>{"★".repeat(full)}{"☆".repeat(5 - full)}</span>;
}
type SectionProps = { data: HomeData };

export function Hero() {
  const { config } = useApp();
  const { copy, labels, media } = config;
  const image = media?.heroImageUrl;
  return (
    <section className={`hero hero-${config.design.layout}${image ? " has-image" : ""}`}
      style={image ? { backgroundImage: `url("${image}")` } : undefined}>
      <div className="container hero-inner">
        <div className="hero-text">
          {config.business.city ? <p className="eyebrow">{config.business.city}</p> : null}
          <h1>{copy.heroTitle || config.appName}</h1>
          <p className="lead">{copy.heroSubtitle}</p>
          <div className="actions">
            {hasModule(config, "booking") ? <Link href="/book/" className="btn">Book {labels.bookingSingular.toLowerCase()}</Link> : null}
            {hasModule(config, "services") ? <Link href="/services/" className="btn btn-ghost">See {labels.catalogTitle.toLowerCase()}</Link> : null}
          </div>
        </div>
        {config.design.layout === "split" ? <div className="hero-visual" aria-hidden="true" /> : null}
      </div>
    </section>
  );
}

function Highlights() {
  const { copy } = useApp().config;
  if (!copy.highlights?.length) return null;
  return (
    <section className="container section highlights">
      <ul>{copy.highlights.map((h) => <li key={h}>{h}</li>)}</ul>
    </section>
  );
}

function Services({ data }: SectionProps) {
  const { config } = useApp();
  if (!hasModule(config, "services") || !data.services.length) return null;
  return (
    <section className="container section" id="services">
      <h2>{config.labels.catalogTitle}</h2>
      <ul className="grid">
        {data.services.slice(0, 6).map((s) => (
          <li key={s.id} className="card">
            <h3>{s.name}</h3>
            <p className="muted">{s.durationMin ? `${s.durationMin} min` : ""}</p>
            <p className="price">{inr(s.price)}</p>
            {hasModule(config, "booking") ? <Link href={`/book/?service=${encodeURIComponent(s.id)}`}>Book →</Link> : null}
          </li>
        ))}
      </ul>
      {data.services.length > 6 ? <Link href="/services/">All {config.labels.catalogTitle.toLowerCase()} →</Link> : null}
    </section>
  );
}

function Packages({ data }: SectionProps) {
  const { config } = useApp();
  if (!hasModule(config, "packages") || !data.packages.length) return null;
  return (
    <section className="section band" id="pricing">
      <div className="container">
        <h2>{config.labels.packagesTitle}</h2>
        <ul className="grid">
          {data.packages.slice(0, 3).map((p) => (
            <li key={p.id} className={`card${p.popular ? " card-popular" : ""}`}>
              <h3>{p.name}</h3>
              <p className="price">{p.price ? inr(p.price) : "Free"}<span className="muted">{p.periodLabel}</span></p>
              <ul className="features">{(p.features || []).slice(0, 4).map((f) => <li key={f}>{f}</li>)}</ul>
            </li>
          ))}
        </ul>
        <Link href="/packages/" className="btn btn-ghost">Compare {config.labels.packagesTitle.toLowerCase()}</Link>
      </div>
    </section>
  );
}

function Team({ data }: SectionProps) {
  const { config } = useApp();
  // The API returns a placeholder "any available" entry when no staff are set up; never show that as a team.
  const staff = data.staff.filter((s) => s.id !== "staff-default");
  if (!hasModule(config, "team") || !staff.length) return null;
  return (
    <section className="container section" id="team">
      <h2>Our {config.labels.staffPlural.toLowerCase()}</h2>
      <ul className="grid team">
        {staff.map((s) => (
          <li key={s.id} className="card">
            <span className="avatar" aria-hidden="true">{s.name.slice(0, 1)}</span>
            <h3>{s.name}</h3>
            {s.specialty && s.specialty !== "general" ? <p className="muted">{s.specialty}</p> : null}
          </li>
        ))}
      </ul>
    </section>
  );
}

// Only published reviews from verified customers (see tenant_runtime/reviews.py). Hidden when there are none.
function Reviews({ data }: SectionProps) {
  const { config } = useApp();
  const list = data.reviews;
  if (!hasModule(config, "reviews") || !list || !list.reviews.length) return null;
  return (
    <section className="container section" id="reviews">
      <h2>What customers say</h2>
      {list.summary.average !== null ? (
        <p className="rating-summary">
          <Stars value={list.summary.average} /> <strong>{list.summary.average.toFixed(1)}</strong>
          <span className="muted"> from {list.summary.count} verified {list.summary.count === 1 ? "review" : "reviews"}</span>
        </p>
      ) : null}
      <ul className="grid">
        {list.reviews.slice(0, 6).map((r) => (
          <li key={r.id} className="card review">
            <Stars value={r.rating} />
            <p>{r.text}</p>
            <p className="muted small">
              {r.authorName}{r.serviceName ? ` · ${r.serviceName}` : ""}
              {r.createdAt ? ` · ${new Date(r.createdAt).toLocaleDateString("en-IN", { month: "short", year: "numeric" })}` : ""}
            </p>
            {r.reply ? <p className="reply"><strong>Reply from {config.appName}:</strong> {r.reply}</p> : null}
          </li>
        ))}
      </ul>
    </section>
  );
}

function Gallery() {
  const images = useApp().config.media?.galleryImages || [];
  if (!images.length) return null;
  return (
    <section className="container section" id="gallery">
      <h2>Gallery</h2>
      <ul className="gallery">{images.map((src) => <li key={src}><img src={src} alt="" loading="lazy" /></li>)}</ul>
    </section>
  );
}

function About() {
  const { config } = useApp();
  if (!config.copy.about) return null;
  return (
    <section className="container section about" id="about">
      <h2>About {config.appName}</h2>
      <p>{config.copy.about}</p>
    </section>
  );
}

function Faq() {
  const faq = useApp().config.copy.faq || [];
  if (!faq.length) return null;
  return (
    <section className="container section" id="faq">
      <h2>Questions</h2>
      {faq.map((f) => (
        <details key={f.q} className="faq">
          <summary>{f.q}</summary>
          <p>{f.a}</p>
        </details>
      ))}
    </section>
  );
}

function Location() {
  const { config } = useApp();
  const b = config.business;
  if (!hasModule(config, "location") || !b.address) return null;
  const maps = `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(`${config.appName} ${b.address}`)}`;
  return (
    <section className="container section location" id="location">
      <h2>Visit us</h2>
      <p>{b.address}</p>
      <p className="actions">
        <a href={maps} className="btn btn-ghost" target="_blank" rel="noopener noreferrer">Get directions</a>
        {b.phone ? <a href={`tel:${b.phone}`} className="btn btn-ghost">Call {b.phone}</a> : null}
      </p>
    </section>
  );
}

export const HOME_SECTIONS: Record<Section, ComponentType<SectionProps>> = {
  highlights: Highlights,
  services: Services,
  packages: Packages,
  team: Team,
  reviews: Reviews,
  gallery: Gallery,
  about: About,
  faq: Faq,
  location: Location,
};
