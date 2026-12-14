/**
 * Zappora Deploy API — production client for /api/v1 backend routes.
 * Requires ZapporaAPIConfig and a deployed AWS API Gateway (no local simulation).
 */
(function (global) {
  'use strict';

  const ONBOARDING_STORAGE_KEY = 'zappora_onboarding_state';
  const COUNTRIES = [
    'Australia', 'Canada', 'Germany', 'India', 'Singapore',
    'United Arab Emirates', 'United Kingdom', 'United States',
  ];
  const TIMEZONES = [
    'Asia/Kolkata', 'Asia/Dubai', 'Asia/Singapore', 'Australia/Sydney',
    'Europe/Berlin', 'Europe/London', 'America/New_York', 'America/Los_Angeles',
  ];
  const CURRENCIES = ['INR', 'USD', 'AED', 'EUR', 'GBP', 'SGD'];
  const LANGUAGES = ['English', 'Hindi', 'Arabic', 'German', 'French'];

  function apiBase() {
    if (!global.ZapporaAPIConfig) {
      throw new Error('ZapporaAPIConfig is not loaded. Include api-config.js before deploy-api.js.');
    }
    return global.ZapporaAPIConfig.getDeployApiBase();
  }

  function safeRead(storage, key, fallback) {
    try {
      const raw = storage.getItem(key);
      return raw ? JSON.parse(raw) : fallback;
    } catch {
      return fallback;
    }
  }

  function safeWrite(storage, key, value) {
    try {
      storage.setItem(key, JSON.stringify(value));
    } catch {
      /* ignore */
    }
  }

  function safeRemove(storage, key) {
    try {
      storage.removeItem(key);
    } catch {
      /* ignore */
    }
  }

  function deepMerge(target, source) {
    if (!source || typeof source !== 'object') return target;
    const output = Array.isArray(target) ? target.slice() : { ...(target || {}) };
    Object.keys(source).forEach((key) => {
      const value = source[key];
      if (Array.isArray(value)) output[key] = value.slice();
      else if (value && typeof value === 'object') output[key] = deepMerge(output[key], value);
      else if (value !== undefined) output[key] = value;
    });
    return output;
  }

  function parseBody(options) {
    try {
      return options?.body ? JSON.parse(options.body) : {};
    } catch {
      return {};
    }
  }

  let authTokenProvider = null;

  function setAuthTokenProvider(provider) {
    authTokenProvider = typeof provider === 'function' ? provider : null;
  }

  async function resolveAuthToken() {
    if (authTokenProvider) {
      try {
        const token = await authTokenProvider();
        if (token) return token;
      } catch {
        /* fall through */
      }
    }
    for (const source of [sessionStorage, localStorage]) {
      try {
        const raw = source.getItem('zappora.auth.tokens');
        if (!raw) continue;
        const tokens = JSON.parse(raw);
        if (tokens.expiresAt > Date.now()) {
          return tokens.accessToken || tokens.idToken || null;
        }
      } catch {
        /* ignore */
      }
    }
    return null;
  }

  async function request(path, options) {
    const url = `${apiBase()}${path}`;
    const headers = {
      'Content-Type': 'application/json',
      Accept: 'application/json',
      ...(options?.headers || {}),
    };

    const token = await resolveAuthToken();
    if (token) headers.Authorization = `Bearer ${token}`;

    const res = await fetch(url, { ...options, headers });
    let body = {};
    try {
      body = await res.json();
    } catch {
      body = {};
    }

    if (!res.ok) {
      const message = body.error || body.message || `Request failed (${res.status})`;
      const error = new Error(message);
      error.status = res.status;
      throw error;
    }

    return body;
  }

  function getOnboardingState() {
    return safeRead(sessionStorage, ONBOARDING_STORAGE_KEY, null);
  }

  function saveOnboardingState(partialState) {
    const current = getOnboardingState() || {};
    const nextState = deepMerge(current, partialState);
    safeWrite(sessionStorage, ONBOARDING_STORAGE_KEY, nextState);
    return nextState;
  }

  function clearOnboardingState() {
    safeRemove(sessionStorage, ONBOARDING_STORAGE_KEY);
  }

  function validateDomain(payload) {
    return request('/domains/validate', { method: 'POST', body: JSON.stringify(payload) });
  }

  function saveOnboarding(payload) {
    return request('/onboarding', { method: 'POST', body: JSON.stringify(payload) });
  }

  function startTrial(payload) {
    return request('/billing/trial', { method: 'POST', body: JSON.stringify(payload) });
  }

  function contactSales(payload) {
    return request('/billing/contact-sales', { method: 'POST', body: JSON.stringify(payload) });
  }

  function createDeployment(payload) {
    return request('/deploy', { method: 'POST', body: JSON.stringify(payload) });
  }

  const COMPLETE_DEPLOYMENT_STATUSES = new Set(['ready', 'live', 'completed', 'succeeded']);

  function isDeploymentComplete(status) {
    return COMPLETE_DEPLOYMENT_STATUSES.has(String(status || '').toLowerCase());
  }

  function getDeploymentStatus(deploymentId) {
    return request(`/deploy/${deploymentId}`, { method: 'GET' });
  }

  function getArtifactDownloadUrl(deploymentId, artifactType) {
    return request(`/deploy/${deploymentId}/artifacts/${artifactType}`, { method: 'GET' });
  }

  /** Signed-in user's deployments (server-side), so the dashboard is not tied to one browser's storage. */
  function listMyDeployments() {
    return request('/deployments', { method: 'GET' });
  }

  global.ZapporaDeployAPI = {
    get apiBase() { return apiBase(); },
    setAuthTokenProvider,
    COUNTRIES,
    TIMEZONES,
    CURRENCIES,
    LANGUAGES,
    validateDomain,
    saveOnboarding,
    startTrial,
    contactSales,
    createDeployment,
    getDeploymentStatus,
    isDeploymentComplete,
    getArtifactDownloadUrl,
    listMyDeployments,
    getOnboardingState,
    saveOnboardingState,
    clearOnboardingState,
  };
})(typeof window !== 'undefined' ? window : globalThis);
