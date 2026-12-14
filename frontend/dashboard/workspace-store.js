import { AuthService } from '../components/auth/auth-service.js';

const DASHBOARD_KEY = 'zappora_dashboard_state';
const ONBOARDING_KEY = 'zappora_onboarding_runtime';
const ONBOARDING_API_KEY = 'zappora_onboarding_state';
const BILLING_KEY = 'zappora_billing';
const WORKSPACE_PREFS_PREFIX = 'zappora_workspace_prefs';

function safeRead(storage, key) {
  try {
    const raw = storage.getItem(key);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function safeWrite(storage, key, value) {
  try {
    storage.setItem(key, JSON.stringify(value));
  } catch {
    /* ignore quota issues */
  }
}

function readRaw(key) {
  try {
    return sessionStorage.getItem(key) || localStorage.getItem(key) || '';
  } catch {
    return '';
  }
}

function workspacePrefsKey(user) {
  const id = user?.sub || user?.email || 'default';
  return `${WORKSPACE_PREFS_PREFIX}:${id}`;
}

function loadWorkspacePrefs(user) {
  return safeRead(localStorage, workspacePrefsKey(user)) || {};
}

function saveWorkspacePrefs(user, prefs) {
  safeWrite(localStorage, workspacePrefsKey(user), prefs);
}

function safeJsonParse(raw) {
  try {
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function readLocalPreviewContext() {
  const previewUrl = readRaw('zappora_preview_url');
  const appName = readRaw('zappora_app_name');
  const prompt = readRaw('zappora_app_prompt');
  if (!previewUrl && !appName && !prompt) return null;

  return {
    previewUrl,
    appName: appName || 'My App',
    prompt,
    color: readRaw('zappora_app_color') || '#8a3293',
    selectedTemplate: readRaw('zappora_selected_template') || 'Business Starter',
    jobId: readRaw('zappora_job_id') || '',
    businessConfiguration: safeJsonParse(readRaw('zappora_business_config')),
    generatedCode: safeJsonParse(readRaw('zappora_generated_code')),
    deploymentSettings: safeJsonParse(readRaw('zappora_deployment_settings')),
  };
}

function buildDefaultWorkspace(user) {
  const email = user?.email || '';
  const name = user?.name || email.split('@')[0] || 'Workspace';
  const prefs = loadWorkspacePrefs(user);
  return {
    workspaceId: '',
    tenantId: '',
    workspaceName: prefs.workspaceName || `${name}'s Workspace`,
    businessName: prefs.businessName || name,
    businessCategory: prefs.businessCategory || 'General',
    country: prefs.country || 'India',
    timezone: prefs.timezone || 'Asia/Kolkata',
    currency: prefs.currency || 'INR',
    language: prefs.language || 'English',
  };
}

function buildAppFromPreview(preview = {}) {
  return {
    appId: preview.appId || preview.jobId || '',
    appName: preview.appName || 'My App',
    prompt: preview.prompt || '',
    previewUrl: preview.previewUrl || '',
    selectedTemplate: preview.selectedTemplate || 'Business Starter',
    status: preview.previewUrl ? 'preview' : 'draft',
    color: preview.color || '',
  };
}

function isDeploymentComplete(status) {
  return globalThis.ZapporaDeployAPI?.isDeploymentComplete
    ? globalThis.ZapporaDeployAPI.isDeploymentComplete(status)
    : ['ready', 'live', 'completed', 'succeeded'].includes(String(status || '').toLowerCase());
}

function normalizeDeployment(item) {
  const source = item && typeof item === 'object' ? item : {};
  const rawStatus = source.status || 'unknown';
  return {
    id: source.id || source.deploymentId || '',
    status: isDeploymentComplete(rawStatus) ? 'ready' : rawStatus,
    percent: source.percent || source.percentComplete || 0,
    startedAt: source.startedAt || source.createdAt || '',
    platforms: source.platforms || [],
    domain: source.domain || {},
    workspace: source.workspace || {},
    artifacts: source.artifacts || {},
    stages: source.stages || [],
    estimatedSecondsRemaining: source.estimatedSecondsRemaining || 0,
  };
}

function ensureDashboardSeed(localPreview) {
  const existing = safeRead(sessionStorage, DASHBOARD_KEY);
  if (existing?.app?.previewUrl || existing?.deployment?.id) return existing;

  if (!localPreview?.previewUrl && !localPreview?.appName) return existing;

  const app = buildAppFromPreview(localPreview);
  const seed = {
    app,
    preview: app,
    features: [],
    platforms: ['web'],
  };
  safeWrite(sessionStorage, DASHBOARD_KEY, { ...(existing || {}), ...seed });
  return safeRead(sessionStorage, DASHBOARD_KEY);
}

export function loadWorkspaceState() {
  const user = AuthService.getCurrentUser();
  const localPreview = readLocalPreviewContext();
  ensureDashboardSeed(localPreview);

  const dashboardState = safeRead(sessionStorage, DASHBOARD_KEY);
  const onboardingRuntime = safeRead(sessionStorage, ONBOARDING_KEY);
  const onboardingSaved = safeRead(sessionStorage, ONBOARDING_API_KEY);
  const billingSelection = safeRead(sessionStorage, BILLING_KEY);
  const savedPrefs = loadWorkspacePrefs(user);
  const onboarding = onboardingRuntime || onboardingSaved || {};

  const deployments = dashboardState?.deployment
    ? [normalizeDeployment(dashboardState.deployment)]
    : onboarding.deployment?.id || onboarding.deployment?.deploymentId
      ? [normalizeDeployment(onboarding.deployment)]
      : [];

  const workspace = {
    ...buildDefaultWorkspace(user),
    ...savedPrefs,
    ...(dashboardState?.workspace || {}),
    ...(onboarding.workspace || {}),
  };

  const app = buildAppFromPreview({
    ...(localPreview || {}),
    ...(dashboardState?.app || {}),
    ...(onboarding.preview || {}),
  });

  const billing = {
    planName: billingSelection?.planName || dashboardState?.billing?.planName || onboarding.selectedPlan?.name || 'No active plan',
    planId: billingSelection?.planId || dashboardState?.billing?.planId || onboarding.selectedPlan?.billingPlanId || '',
    price: billingSelection?.price || dashboardState?.billing?.price || onboarding.selectedPlan?.price || null,
    priceLabel: billingSelection?.priceLabel || dashboardState?.billing?.priceLabel || onboarding.selectedPlan?.priceLabel || '',
    period: billingSelection?.period || dashboardState?.billing?.period || onboarding.selectedPlan?.period || '/month',
    currency: billingSelection?.currency || dashboardState?.billing?.currency || onboarding.selectedPlan?.currency || 'INR',
    paymentMethod: dashboardState?.billing?.paymentMethod || onboarding.billing?.paymentMethod || '',
    paymentStatus: dashboardState?.billing?.paymentStatus || onboarding.billing?.paymentStatus || '',
    trialDays: billingSelection?.trialDays || dashboardState?.billing?.trialDays || onboarding.selectedPlan?.trialDays || 14,
    coupon: dashboardState?.billing?.coupon || onboarding.billing?.coupon || '',
    promoCode: dashboardState?.billing?.promoCode || onboarding.billing?.promoCode || '',
  };

  const organization = {
    companyName: workspace.businessName,
    phone: savedPrefs.phone || '',
    address: savedPrefs.address || '',
    website: savedPrefs.website || '',
    gstNumber: savedPrefs.gstNumber || '',
    ...(dashboardState?.organization || {}),
    ...(onboarding.organization || {}),
  };

  const latestDeployment = normalizeDeployment(
    dashboardState?.deployment
    || onboarding.deployment
    || deployments[deployments.length - 1]
  );

  const allDeployments = deployments.length
    ? deployments.map(normalizeDeployment)
    : latestDeployment.id ? [latestDeployment] : [];

  const apps = [];
  if (app.appName || app.previewUrl) {
    apps.push({
      ...app,
      isPrimary: true,
      workspaceId: workspace.workspaceId,
      deploymentStatus: latestDeployment.status,
      liveUrl: latestDeployment.artifacts?.liveUrl
        || latestDeployment.domain?.liveDomain
        || latestDeployment.artifacts?.websiteUrl
        || '',
    });
  }

  return {
    user,
    workspace,
    organization,
    app,
    apps,
    billing,
    deployment: latestDeployment,
    deployments: allDeployments,
    features: dashboardState?.features || onboarding.features || [],
    platforms: dashboardState?.platforms || onboarding.platforms || ['web'],
    developerAccounts: dashboardState?.developerAccounts || onboarding.developerAccounts || {},
    hasCompletedOnboarding: Boolean(
      isDeploymentComplete(dashboardState?.deployment?.status)
      || isDeploymentComplete(latestDeployment.status),
    ),
    isEmpty: apps.length === 0 && allDeployments.length === 0,
    localPreview,
  };
}

export function saveWorkspaceState(patch) {
  const current = safeRead(sessionStorage, DASHBOARD_KEY) || {};
  const next = {
    ...current,
    ...patch,
    workspace: { ...(current.workspace || {}), ...(patch.workspace || {}) },
    billing: { ...(current.billing || {}), ...(patch.billing || {}) },
    organization: { ...(current.organization || {}), ...(patch.organization || {}) },
    deployment: { ...(current.deployment || {}), ...(patch.deployment || {}) },
    app: { ...(current.app || {}), ...(patch.app || {}) },
  };
  safeWrite(sessionStorage, DASHBOARD_KEY, next);
  return next;
}

export function updateWorkspaceSettings(settings) {
  const user = AuthService.getCurrentUser();
  const prefs = {
    workspaceName: settings.workspaceName,
    businessName: settings.businessName,
    country: settings.country,
    timezone: settings.timezone,
    currency: settings.currency,
    language: settings.language,
    phone: settings.phone,
    address: settings.address,
    website: settings.website,
    gstNumber: settings.gstNumber,
  };
  saveWorkspacePrefs(user, prefs);

  return saveWorkspaceState({
    workspace: settings,
    organization: {
      companyName: settings.businessName,
      phone: settings.phone,
      address: settings.address,
      website: settings.website,
      gstNumber: settings.gstNumber,
    },
  });
}

/**
 * When this browser has no saved deployment (new device, cleared storage), load the user's newest
 * deployment from the API, then refresh it so status and liveUrl are current.
 */
export async function hydrateDeploymentFromServer() {
  const current = safeRead(sessionStorage, DASHBOARD_KEY);
  if (current?.deployment?.id || !globalThis.ZapporaDeployAPI?.listMyDeployments) return null;
  const result = await globalThis.ZapporaDeployAPI.listMyDeployments();
  const latest = (result?.deployments || [])[0];
  if (!latest?.deploymentId) return null;
  saveWorkspaceState({
    deployment: { id: latest.deploymentId, status: latest.status, percent: latest.percent },
    app: { appName: latest.appName, previewUrl: latest.previewUrl },
  });
  return refreshDeploymentFromApi(latest.deploymentId);
}

export async function refreshDeploymentFromApi(deploymentId) {
  if (!deploymentId || !globalThis.ZapporaDeployAPI?.getDeploymentStatus) return null;
  const result = await globalThis.ZapporaDeployAPI.getDeploymentStatus(deploymentId);
  if (!result?.deployment) return null;
  saveWorkspaceState({ deployment: result.deployment });
  return result.deployment;
}
