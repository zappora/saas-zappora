// Relay for "Continue with Google" in generated apps. Google sends every app here (one fixed address).
// The page only forwards the code to the app's own API, whose address comes from the server-signed state,
// then returns the browser to that app. It never sees tokens and holds no secrets.
const status = document.getElementById('status');

function fail(message) {
  status.textContent = message;
}

/** The state is `base64url(json).signature`; the API verifies the signature, we only read the API address. */
function readState(state) {
  try {
    const body = String(state || '').split('.')[0].replace(/-/g, '+').replace(/_/g, '/');
    return JSON.parse(atob(body + '='.repeat((4 - (body.length % 4)) % 4)));
  } catch (_) {
    return null;
  }
}

/** Defence in depth: only ever post to a Zappora tenant API. */
function isTenantApi(url) {
  try {
    const parsed = new URL(url);
    return (
      parsed.protocol === 'https:' &&
      parsed.hostname.endsWith('.execute-api.us-east-1.amazonaws.com') &&
      parsed.pathname.startsWith('/api/v1/apps/')
    );
  } catch (_) {
    return false;
  }
}

async function main() {
  const params = new URLSearchParams(window.location.search);
  const code = params.get('code');
  const state = params.get('state');
  window.history.replaceState({}, '', window.location.pathname);

  if (params.get('error')) {
    fail('Google sign-in was cancelled. You can close this tab and try again from the app.');
    return;
  }
  const payload = readState(state);
  if (!code || !payload || !isTenantApi(payload.a)) {
    fail('This sign-in link is not valid. Please go back to the app and try again.');
    return;
  }
  try {
    status.textContent = 'Verifying your account…';
    const response = await fetch(`${payload.a.replace(/\/+$/, '')}/auth/google/complete`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code, state }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.redirectUrl) {
      fail(data.error || 'Sign-in failed. Please go back to the app and try again.');
      return;
    }
    const target = new URL(data.redirectUrl);
    if (target.protocol !== 'https:') {
      fail('Sign-in failed. Please go back to the app and try again.');
      return;
    }
    status.textContent = 'Success! Taking you back to your app…';
    window.location.replace(target.toString());
  } catch (_) {
    fail('We could not reach the app. Please check your connection and try again.');
  }
}

main();
