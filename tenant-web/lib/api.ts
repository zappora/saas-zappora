// Typed client for tenant_runtime/api.py. Bearer tokens only; the tenant API key never reaches the browser.
import { getSession, type Session } from "./session";

export type Service = { id: string; name: string; price?: number; durationMin?: number; category?: string };
export type Staff = { id: string; name: string; specialty?: string };
export type Slot = { start: string; end?: string; available?: boolean };
export type Package = {
  id: string;
  name: string;
  price: number;
  periodLabel?: string;
  features?: string[];
  planId?: string;
  popular?: boolean;
};
export type Booking = {
  id: string;
  serviceName: string;
  stylistName?: string;
  start: string;
  status: string;
  amount?: number;
  customer?: string;
  customerEmail?: string;
};
export type Customer = { id: string; name?: string; email?: string; phone?: string };
export type PaymentOrder = { orderId: string; amount: number; currency: string; keyId?: string };
export type Review = {
  id: string;
  rating: number;
  text: string;
  authorName: string;
  serviceName?: string;
  reply?: string;
  createdAt?: string;
  status?: "pending" | "published" | "hidden";
};
export type ReviewList = { reviews: Review[]; summary: { count: number; average: number | null } };

export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
  }
}

export function createApi(apiUrl: string) {
  const base = apiUrl.replace(/\/+$/, "");

  async function request<T>(path: string, init: RequestInit = {}, auth = false): Promise<T> {
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    const session = getSession();
    if (auth || session) {
      if (!session && auth) throw new ApiError("Please sign in to continue.", 401);
      if (session) headers.Authorization = `Bearer ${session.accessToken}`;
    }
    const res = await fetch(`${base}${path}`, { ...init, headers: { ...headers, ...(init.headers || {}) } });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new ApiError((data as { error?: string }).error || "Something went wrong. Please try again.", res.status);
    return data as T;
  }

  const post = (body: unknown): RequestInit => ({ method: "POST", body: JSON.stringify(body) });

  return {
    services: () => request<{ services: Service[] }>("/services").then((d) => d.services || []),
    staff: () => request<{ stylists: Staff[] }>("/stylists").then((d) => d.stylists || []),
    packages: () => request<{ packages: Package[] }>("/packages").then((d) => d.packages || []),
    slots: (date: string, staffId: string, serviceId: string) =>
      request<{ slots: Slot[] }>(
        `/slots?date=${encodeURIComponent(date)}&stylistId=${encodeURIComponent(staffId)}&serviceId=${encodeURIComponent(serviceId)}`,
      ).then((d) => d.slots || []),
    createBooking: (body: Record<string, unknown>) => request<Booking>("/bookings", post(body)),
    bookings: () => request<{ bookings: Booking[] }>("/bookings", {}, true).then((d) => d.bookings || []),
    customers: () => request<{ customers: Customer[] }>("/customers", {}, true).then((d) => d.customers || []),
    analytics: () => request<Record<string, unknown>>("/analytics/summary", {}, true),
    updateSite: (body: Record<string, unknown>) =>
      request<{ site: Record<string, unknown> }>("/site", { method: "PATCH", body: JSON.stringify(body) }, true),
    reviews: () => request<ReviewList>("/reviews"),
    myReviewedBookings: () => request<{ bookingIds: string[] }>("/reviews/mine", {}, true).then((d) => d.bookingIds || []),
    createReview: (body: { bookingId: string; rating: number; text: string; authorName: string }) =>
      request<{ review: Review }>("/reviews", post(body), true),
    moderateReview: (id: string, body: { status?: Review["status"]; reply?: string }) =>
      request<{ review: Review }>(`/reviews/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify(body) }, true),
    /** Upload an image via a presigned S3 PUT and return its public URL. */
    uploadImage: async (file: File, purpose: "logo" | "hero" | "gallery"): Promise<string> => {
      if (!["image/jpeg", "image/png", "image/webp"].includes(file.type)) throw new ApiError("Use a JPEG, PNG or WebP image.", 400);
      // shortcut: size is checked in the browser only; a presigned PUT cannot cap size. Move to presigned POST with
      // content-length-range if uploads are abused.
      if (file.size > 5 * 1024 * 1024) throw new ApiError("Images must be 5 MB or smaller.", 400);
      const slot = await request<{ uploadUrl: string; publicUrl: string }>(
        "/media/upload-url", post({ purpose, filename: file.name, contentType: file.type }), true);
      const put = await fetch(slot.uploadUrl, { method: "PUT", headers: { "Content-Type": file.type }, body: file });
      if (!put.ok) throw new ApiError("Upload failed. Please try again.", put.status);
      return slot.publicUrl;
    },
    profile: () => request<Record<string, unknown>>("/profile", {}, true),
    updateProfile: (body: Record<string, unknown>) => request<Record<string, unknown>>("/profile", { method: "PATCH", body: JSON.stringify(body) }, true),
    googleStart: (challenge: string, returnPath: string) =>
      request<{ authorizeUrl: string }>("/auth/google/start", post({ challenge, returnPath })),
    googleRedeem: (ticket: string, secret: string) =>
      request<{ accessToken: string; email: string; name: string; role: string; userRef: string; provider: string; returnPath: string; expiresAt: string }>(
        "/auth/google/redeem", post({ ticket, secret })),
    logout: () => request<{ success: boolean }>("/auth/logout", post({}), true),
    me: () => request<{ email: string; name: string; role: string; userRef: string; provider: string }>("/auth/me", {}, true),
    deleteAccount: () => request<{ status: string }>("/account/delete", post({ confirm: true }), true),
    signin: (email: string, password: string) =>
      request<{ accessToken: string; email: string; name: string; role: string }>("/auth/signin", post({ email, password })),
    signup: (name: string, email: string, password: string) =>
      request<{ accessToken?: string; email: string; name: string; role: string }>("/auth/signup", post({ name, email, password })),
    createPaymentOrder: (amountPaise: number, notes: Record<string, string>) =>
      request<PaymentOrder>("/payments", post({ amount: amountPaise, currency: "INR", notes, customerEmail: getSession()?.email || "" }), true),
    verifyPayment: (body: { orderId: string; paymentId: string; signature: string }) =>
      request<Record<string, unknown>>("/payments/verify", post(body), true),
  };
}

export type Api = ReturnType<typeof createApi>;
export type { Session };
