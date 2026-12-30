// Browser half of "Continue with Google". The secret never leaves this tab: the server only sees its SHA-256
// when the login starts, and the one-time code from Google's redirect is useless without the secret.
import type { Api } from "./api";

const KEY = "zp_auth_secret";

function b64url(bytes: Uint8Array): string {
  let bin = "";
  bytes.forEach((b) => (bin += String.fromCharCode(b)));
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

/** Only same-site relative paths, to avoid an open redirect. */
export function safeReturnPath(value: string | null | undefined): string {
  return value && value.startsWith("/") && !value.startsWith("//") && !value.includes("\\") ? value : "";
}

export async function startGoogleLogin(api: Api, returnPath: string): Promise<void> {
  const secret = b64url(crypto.getRandomValues(new Uint8Array(32)));
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(secret)));
  window.sessionStorage.setItem(KEY, secret);
  const { authorizeUrl } = await api.googleStart(b64url(digest), safeReturnPath(returnPath));
  window.location.assign(authorizeUrl);
}

export async function redeemGoogleLogin(api: Api, ticket: string) {
  const secret = window.sessionStorage.getItem(KEY) || "";
  window.sessionStorage.removeItem(KEY);
  return api.googleRedeem(ticket, secret);
}
