"use client";

// Owner edits to copy, design and images, saved via PATCH /site (owner/admin only, validated server-side in
// tenant_runtime/site_design.py). The public site shows them on next load, without a redeploy.
// Every copy field is sent on save, so a field left empty is cleared.
import { useState } from "react";
import { useApp } from "./AppProvider";
import { ErrorNote } from "./Frame";
import type { Copy, Design } from "@/lib/config";

const OPTIONS: Record<Exclude<keyof Design, "sectionOrder" | "primary">, string[]> = {
  layout: ["split", "centered", "editorial", "banner"],
  typography: ["modern", "elegant", "bold", "friendly"],
  shape: ["sharp", "soft", "round"],
  tone: ["light", "warm", "dark"],
  density: ["airy", "compact"],
  cards: ["outline", "elevated", "filled"],
};
const MAX_GALLERY = 12;

function ImagePicker({ label, url, onPick, onClear, busy }: {
  label: string; url: string; onPick: (f: File) => void; onClear: () => void; busy: boolean;
}) {
  return (
    <div className="image-picker">
      <span className="field-label">{label}</span>
      {url ? <img src={url} alt="" /> : <p className="muted small">No image</p>}
      <label className="btn btn-small btn-ghost">
        {busy ? "Uploading…" : url ? "Replace" : "Upload"}
        <input type="file" accept="image/jpeg,image/png,image/webp" hidden disabled={busy}
          onChange={(e) => { const f = e.target.files?.[0]; if (f) onPick(f); e.target.value = ""; }} />
      </label>
      {url ? <button type="button" className="link-btn" onClick={onClear}>Remove</button> : null}
    </div>
  );
}

export function WebsiteEditor() {
  const { config, api, refreshSite } = useApp();
  const [copy, setCopy] = useState<Copy>({ ...config.copy, highlights: [...(config.copy.highlights || [])], faq: [...(config.copy.faq || [])] });
  const [design, setDesign] = useState<Partial<Design>>({ ...config.design });
  const [images, setImages] = useState({
    heroImageUrl: config.media?.heroImageUrl || "",
    logoUrl: config.media?.logoUrl || "",
    galleryImages: [...(config.media?.galleryImages || [])],
  });
  const [uploading, setUploading] = useState("");
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");

  async function upload(file: File, purpose: "logo" | "hero" | "gallery") {
    setError("");
    setUploading(purpose);
    try {
      const url = await api.uploadImage(file, purpose);
      setImages((cur) =>
        purpose === "gallery" ? { ...cur, galleryImages: [...cur.galleryImages, url].slice(0, MAX_GALLERY) }
          : { ...cur, [purpose === "hero" ? "heroImageUrl" : "logoUrl"]: url });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setUploading("");
    }
  }

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setStatus("");
    setError("");
    try {
      const { sectionOrder: _order, ...choices } = design;
      const highlights = copy.highlights.map((h) => h.trim()).filter(Boolean);
      const faq = copy.faq.map((f) => ({ q: f.q.trim(), a: f.a.trim() })).filter((f) => f.q && f.a);
      await api.updateSite({ copy: { ...copy, highlights, faq }, design: choices, ...images });
      await refreshSite();
      setStatus("Saved. Your website now shows these changes.");
    } catch (err) {
      setError((err as Error).message);
    }
  }

  const setText = (key: "heroTitle" | "tagline" | "heroSubtitle" | "about", value: string) => setCopy({ ...copy, [key]: value });
  const setHighlight = (i: number, value: string) => {
    const next = [...copy.highlights];
    next[i] = value;
    setCopy({ ...copy, highlights: next });
  };
  const setFaq = (i: number, key: "q" | "a", value: string) =>
    setCopy({ ...copy, faq: copy.faq.map((f, j) => (j === i ? { ...f, [key]: value } : f)) });

  return (
    <form className="form editor" onSubmit={save}>
      <ErrorNote message={error} />
      <h3 className="wide">Text</h3>
      <label>Headline <input maxLength={80} value={copy.heroTitle} onChange={(e) => setText("heroTitle", e.target.value)} placeholder={config.appName} /></label>
      <label>Tagline <input maxLength={60} value={copy.tagline} onChange={(e) => setText("tagline", e.target.value)} /></label>
      <label className="wide">Intro <textarea maxLength={220} rows={2} value={copy.heroSubtitle} onChange={(e) => setText("heroSubtitle", e.target.value)} /></label>
      <label className="wide">About your business <textarea maxLength={900} rows={4} value={copy.about} onChange={(e) => setText("about", e.target.value)} /></label>
      {[0, 1, 2].map((i) => (
        <label key={i}>Highlight {i + 1} <input maxLength={80} value={copy.highlights[i] || ""} onChange={(e) => setHighlight(i, e.target.value)} /></label>
      ))}

      <h3 className="wide">Questions</h3>
      {copy.faq.map((f, i) => (
        <div key={i} className="wide faq-edit">
          <label>Question <input maxLength={140} value={f.q} onChange={(e) => setFaq(i, "q", e.target.value)} /></label>
          <label>Answer <textarea maxLength={400} rows={2} value={f.a} onChange={(e) => setFaq(i, "a", e.target.value)} /></label>
          <button type="button" className="link-btn" onClick={() => setCopy({ ...copy, faq: copy.faq.filter((_, j) => j !== i) })}>Remove question</button>
        </div>
      ))}
      {copy.faq.length < 6 ? (
        <button type="button" className="btn btn-small btn-ghost" onClick={() => setCopy({ ...copy, faq: [...copy.faq, { q: "", a: "" }] })}>Add question</button>
      ) : null}

      <h3 className="wide">Images</h3>
      <ImagePicker label="Logo" url={images.logoUrl} busy={uploading === "logo"} onPick={(f) => upload(f, "logo")} onClear={() => setImages({ ...images, logoUrl: "" })} />
      <ImagePicker label="Hero image" url={images.heroImageUrl} busy={uploading === "hero"} onPick={(f) => upload(f, "hero")} onClear={() => setImages({ ...images, heroImageUrl: "" })} />
      <div className="wide">
        <span className="field-label">Gallery ({images.galleryImages.length}/{MAX_GALLERY})</span>
        <ul className="gallery">
          {images.galleryImages.map((src) => (
            <li key={src}>
              <img src={src} alt="" />
              <button type="button" className="link-btn" onClick={() => setImages({ ...images, galleryImages: images.galleryImages.filter((u) => u !== src) })}>Remove</button>
            </li>
          ))}
        </ul>
        {images.galleryImages.length < MAX_GALLERY ? (
          <label className="btn btn-small btn-ghost">
            {uploading === "gallery" ? "Uploading…" : "Add photo"}
            <input type="file" accept="image/jpeg,image/png,image/webp" hidden disabled={!!uploading}
              onChange={(e) => { const f = e.target.files?.[0]; if (f) upload(f, "gallery"); e.target.value = ""; }} />
          </label>
        ) : null}
      </div>

      <h3 className="wide">Look</h3>
      {(Object.keys(OPTIONS) as (keyof typeof OPTIONS)[]).map((key) => (
        <label key={key}>
          {key[0].toUpperCase() + key.slice(1)}
          <select value={String(design[key] || "")} onChange={(e) => setDesign({ ...design, [key]: e.target.value })}>
            {OPTIONS[key].map((o) => <option key={o} value={o}>{o}</option>)}
          </select>
        </label>
      ))}
      <label>Brand colour <input type="color" value={design.primary || "#7c3aed"} onChange={(e) => setDesign({ ...design, primary: e.target.value })} /></label>
      <button type="submit" className="btn wide" disabled={!!uploading}>Save website</button>
      {status ? <p role="status" className="success wide">{status}</p> : null}
    </form>
  );
}
