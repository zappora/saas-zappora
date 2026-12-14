import { AuthService } from '../components/auth/auth-service.js';
import { getAuthState } from '../components/auth.js';
import { requireAuthentication } from '../components/auth/route-guard.js';
import {
  dashboardHref,
  getAccountLinks,
  getHomeHref,
  getPreviewHref,
  getPricingHref,
  normalizeSection,
} from '../components/dashboard-paths.js';
import {
  fetchPlatformBiSummary,
  getAdminConsoleHref,
  getPlatformAdminNavLink,
  renderPlatformBiDashboard,
  verifyPlatformAdminAccess,
} from '../components/platform-admin.js';
import { hydrateDeploymentFromServer, loadWorkspaceState, refreshDeploymentFromApi, updateWorkspaceSettings } from './workspace-store.js';

const SECTION_META = {
  overview: {
    eyebrow: 'Dashboard',
    title: 'Overview',
    desc: 'Workspace health, deployment status, and subscription snapshot.',
  },
  'platform-admin': {
    eyebrow: 'Platform Operations',
    title: 'Platform Admin',
    desc: 'Real-time business intelligence across tenants, deployments, and revenue.',
  },
  apps: {
    eyebrow: 'Applications',
    title: 'My Apps',
    desc: 'Generated applications linked to your workspace.',
  },
  deployments: {
    eyebrow: 'Infrastructure',
    title: 'Deployments',
    desc: 'Provisioning progress and live deployment artifacts.',
  },
  billing: {
    eyebrow: 'Subscription',
    title: 'Billing',
    desc: 'Plan details, trial status, and payment information.',
  },
  settings: {
    eyebrow: 'Workspace',
    title: 'Settings',
    desc: 'Business profile, localization, and contact details.',
  },
  support: {
    eyebrow: 'Help',
    title: 'Support',
    desc: 'Contact our team or jump to common workspace tasks.',
  },
};

const NAV_ICONS = {
  overview: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></svg>',
  'platform-admin': '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M3 3v18h18"/><path d="M7 14l4-4 3 3 5-6"/></svg>',
  apps: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><rect x="4" y="4" width="16" height="16" rx="2"/><path d="M9 9h6v6H9z"/></svg>',
  deployments: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M12 3v18M3 12h18"/><circle cx="12" cy="12" r="9"/></svg>',
  billing: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><rect x="2" y="5" width="20" height="14" rx="2"/><path d="M2 10h20"/></svg>',
  settings: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="3"/><path d="M12 1v2M12 21v2M4.22 4.22l1.42 1.42M18.36 18.36l1.42 1.42M1 12h2M21 12h2M4.22 19.78l1.42-1.42M18.36 5.64l1.42-1.42"/></svg>',
  support: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M9.5 9.5a2.5 2.5 0 115 0c0 2-2.5 2-2.5 4"/><circle cx="12" cy="17" r=".5" fill="currentColor"/></svg>',
};

let state = null;
let activeSection = 'overview';
const renderedSections = new Set();
let deploymentPoll = null;
let platformAdminPoll = null;
let platformAdminAccess = null;
let platformBiSummary = null;

function escapeHtml(value) {
  return String(value || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function formatPlatforms(platforms) {
  const labels = { web: 'Web', android: 'Android', ios: 'iOS', pwa: 'PWA' };
  return (platforms || []).map((item) => labels[item] || item).join(', ') || 'Web';
}

function formatStatusLabel(status) {
  const value = String(status || 'unknown').toLowerCase();
  if (value === 'ready') return 'Live';
  if (value === 'idle') return 'Not deployed';
  if (value === 'preview') return 'Preview';
  if (value === 'draft') return 'Draft';
  return status || 'Unknown';
}

function statusBadgeClass(status) {
  const value = String(status || '').toLowerCase();
  if (['ready', 'completed', 'success', 'live'].includes(value)) return 'status-badge--success';
  if (['idle', 'pending', 'draft', 'preview', 'queued', 'deploying'].includes(value)) return 'status-badge--idle';
  if (['failed', 'error'].includes(value)) return 'status-badge--failed';
  return 'status-badge--default';
}

function statusBadge(status) {
  return `<span class="status-badge ${statusBadgeClass(status)}">${escapeHtml(formatStatusLabel(status))}</span>`;
}

function getWorkspaceHref() {
  const preview = state?.apps[0]?.previewUrl || state?.localPreview?.previewUrl;
  return preview ? getPreviewHref() : getHomeHref();
}

function getCreateAppHref() {
  return getHomeHref();
}

function truncateUrl(url, max = 42) {
  const text = String(url || '');
  if (text.length <= max) return text;
  return `${text.slice(0, max)}…`;
}

function emptyStateIcon() {
  return `
    <div class="empty-icon" aria-hidden="true">
      <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
        <path d="M12 2L2 7l10 5 10-5-10-5z"/><path d="M2 17l10 5 10-5"/><path d="M2 12l10 5 10-5"/>
      </svg>
    </div>`;
}

function renderEmptyCard(title, copy, ctaLabel, ctaHref, secondaryLabel, secondaryHref) {
  const secondary = secondaryLabel && secondaryHref
    ? `<a class="btn btn--secondary" href="${escapeHtml(secondaryHref)}">${escapeHtml(secondaryLabel)}</a>`
    : '';
  return `
    <article class="dashboard-card dashboard-card--empty dashboard-grid--full">
      ${emptyStateIcon()}
      <p class="dashboard-card__eyebrow">Getting started</p>
      <h3>${escapeHtml(title)}</h3>
      <p class="card-copy">${escapeHtml(copy)}</p>
      <div class="dashboard-card__actions" style="justify-content:center;">
        <a class="btn btn--primary" href="${escapeHtml(ctaHref)}">${escapeHtml(ctaLabel)}</a>
        ${secondary}
      </div>
    </article>`;
}

function renderKeyValueCard(title, rows) {
  const items = rows.filter((row) => row.value).map((row) => `
    <div class="metric-tile"><span>${escapeHtml(row.label)}</span><strong>${escapeHtml(row.value)}</strong></div>
  `).join('');

  return `
    <article class="dashboard-card">
      <p class="dashboard-card__eyebrow">${escapeHtml(title)}</p>
      <div class="metric-grid">${items || '<p class="card-copy">No data yet.</p>'}</div>
    </article>`;
}

function renderProgressBar(percent, label) {
  const value = Math.max(0, Math.min(100, Number(percent) || 0));
  return `
    <div class="progress-block">
      <div class="progress-block__label">
        <span>${escapeHtml(label || 'Progress')}</span>
        <span>${value}%</span>
      </div>
      <div class="progress-track"><span style="width:${value}%"></span></div>
    </div>`;
}

function getSessionUser() {
  return getAuthState().user || state?.user || AuthService.getCurrentUser() || null;
}

function buildSidebarLinks() {
  const user = getSessionUser();
  const links = getAccountLinks(user);
  const adminLink = getPlatformAdminNavLink(user);
  if (adminLink && platformAdminAccess?.allowed !== false) {
    links.splice(1, 0, adminLink);
  }
  return links;
}

function renderSidebar() {
  const nav = document.getElementById('dashboard-nav');
  const links = buildSidebarLinks();
  nav.innerHTML = links.map((item) => {
    const isActive = item.id === activeSection;
    const classes = [
      item.highlight ? 'dashboard-nav__admin' : '',
      isActive ? 'is-active' : '',
    ].filter(Boolean).join(' ');
    return `
    <a href="${item.href}" data-section-link="${item.id}"${item.external ? ' data-external="true"' : ''}${classes ? ` class="${classes}"` : ''}${isActive ? ' aria-current="page"' : ''}>
      ${NAV_ICONS[item.id] || ''}
      <span>${escapeHtml(item.label)}</span>
    </a>`;
  }).join('');

  nav.querySelectorAll('[data-section-link]').forEach((link) => {
    link.addEventListener('click', (event) => {
      if (link.dataset.external === 'true') return;
      event.preventDefault();
      navigateTo(link.dataset.sectionLink, true);
    });
  });

  const user = getSessionUser();
  document.getElementById('sidebar-user-email').textContent = user?.email || user?.name || 'Signed in';

  const userCard = document.querySelector('.dashboard-user-card');
  let roleBadge = userCard?.querySelector('.dashboard-user-card__role');
  if (getPlatformAdminNavLink(user)) {
    if (!roleBadge && userCard) {
      roleBadge = document.createElement('p');
      roleBadge.className = 'dashboard-user-card__role';
      userCard.appendChild(roleBadge);
    }
    if (roleBadge) roleBadge.textContent = 'Platform Admin';
  } else if (roleBadge) {
    roleBadge.remove();
  }
}

function bindTopbarActions() {
  const workspaceCta = document.getElementById('dashboard-cta');
  const homeCta = document.getElementById('dashboard-home-cta');
  if (workspaceCta) workspaceCta.href = getWorkspaceHref();
  if (homeCta) homeCta.href = getCreateAppHref();
}

function navigateTo(section, updateHash = false) {
  if (section === 'platform-admin') {
    window.location.assign(getAdminConsoleHref());
    return;
  }
  activeSection = normalizeSection(section);
  if (updateHash) {
    const nextHash = activeSection === 'overview' ? '' : `#${activeSection}`;
    history.replaceState(null, '', `${window.location.pathname}${nextHash}`);
  }

  document.querySelectorAll('.dashboard-section').forEach((panel) => {
    panel.classList.toggle('is-active', panel.dataset.section === activeSection);
  });

  document.querySelectorAll('[data-section-link]').forEach((link) => {
    const isActive = link.dataset.sectionLink === activeSection;
    link.classList.toggle('is-active', isActive);
    if (isActive) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  });

  const meta = SECTION_META[activeSection] || SECTION_META.overview;
  document.getElementById('section-eyebrow').textContent = meta.eyebrow;
  document.getElementById('section-title').textContent = meta.title;
  const descEl = document.getElementById('section-desc');
  if (descEl) descEl.textContent = meta.desc;
  document.title = `${meta.title} — Zappora Dashboard`;

  if (!renderedSections.has(activeSection)) {
    renderSection(activeSection);
    renderedSections.add(activeSection);
  } else if (activeSection === 'platform-admin') {
    refreshPlatformBi(false);
  }

  if (activeSection === 'settings') populateSettingsForm();
}

function renderSection(section) {
  switch (section) {
    case 'overview':
      renderOverview();
      break;
    case 'apps':
      renderApps();
      break;
    case 'deployments':
      renderDeployments();
      break;
    case 'billing':
      renderBilling();
      break;
    case 'platform-admin':
      renderPlatformAdmin();
      break;
    default:
      break;
  }
}

function renderAdminOverviewCard() {
  const user = getSessionUser();
  if (!getPlatformAdminNavLink(user)) return '';
  return `
    <article class="dashboard-card dashboard-card--admin dashboard-grid--full">
      <p class="dashboard-card__eyebrow">Platform Operations</p>
      <h3>Zappora Platform Admin</h3>
      <p class="card-copy">Open the production ops console for live tenant telemetry, deployment health, plan mix, and estimated MRR.</p>
      <div class="dashboard-card__actions">
        <a class="btn btn--primary" href="${escapeHtml(getAdminConsoleHref())}">Open Platform Admin Console</a>
      </div>
    </article>`;
}

async function renderPlatformAdmin() {
  const panel = document.getElementById('platform-admin-panel');
  if (!panel) return;

  if (!platformAdminAccess?.allowed) {
    panel.innerHTML = renderEmptyCard(
      'Platform admin access required',
      'Sign in with an allowlisted operator email to view platform BI.',
      'Back to Overview',
      dashboardHref(),
    );
    return;
  }

  panel.innerHTML = '<p class="card-copy platform-admin-loading">Loading platform telemetry…</p>';
  await refreshPlatformBi(true);
}

async function refreshPlatformBi(forceRender = true) {
  const panel = document.getElementById('platform-admin-panel');
  if (!panel || !platformAdminAccess?.allowed) return;

  try {
    platformBiSummary = await fetchPlatformBiSummary();
    if (forceRender || activeSection === 'platform-admin') {
      panel.innerHTML = renderPlatformBiDashboard(platformBiSummary, {
        updatedLabel: `Live · refreshed ${new Date().toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' })}`,
      });
      bindPlatformAdminActions(panel);
    }
  } catch (error) {
    if (forceRender || activeSection === 'platform-admin') {
      panel.innerHTML = `
        <article class="dashboard-card dashboard-grid--full">
          <p class="dashboard-card__eyebrow">Platform Admin</p>
          <h3>Could not load platform BI</h3>
          <p class="card-copy">${escapeHtml(error.message || 'Unknown error')}</p>
          <div class="dashboard-card__actions">
            <button type="button" class="btn btn--primary" data-action="refresh-platform-bi">Retry</button>
          </div>
        </article>`;
      bindPlatformAdminActions(panel);
    }
  }
}

function bindPlatformAdminActions(container = document) {
  container.querySelector('[data-action="refresh-platform-bi"]')?.addEventListener('click', () => {
    refreshPlatformBi(true);
  });
}

function renderOverview() {
  const workspace = state.workspace;
  const billing = state.billing;
  const deployment = state.deployment;

  document.getElementById('overview-badge').textContent = state.hasCompletedOnboarding ? 'Live Workspace' : 'Workspace';
  document.getElementById('overview-workspace-name').textContent = workspace.workspaceName || 'Your Workspace';
  document.getElementById('overview-workspace-copy').textContent = state.isEmpty
    ? 'Generate an app from the homepage, then return here to manage preview, deployment, and billing.'
    : 'Your generated app, deployment status, and subscription are synced here.';

  document.getElementById('overview-stats').innerHTML = `
    <div><span>Plan</span><strong>${escapeHtml(billing.planName || 'No plan')}</strong></div>
    <div><span>Deployment</span><strong>${escapeHtml(formatStatusLabel(deployment.status === 'ready' ? 'ready' : deployment.status || 'idle'))}</strong></div>
    <div><span>Apps</span><strong>${state.apps.length}</strong></div>
    <div><span>Live URL</span><strong>${escapeHtml(truncateUrl(deployment.artifacts?.liveUrl || deployment.domain?.liveDomain || deployment.artifacts?.websiteUrl || 'Pending'))}</strong></div>
  `;

  document.getElementById('overview-cards').innerHTML = [
    renderAdminOverviewCard(),
    state.isEmpty
    ? renderEmptyCard(
      'Create your first app',
      'Start on the Zappora homepage with a prompt. Your app will appear here automatically.',
      'Go to Homepage',
      getCreateAppHref(),
      'Open Workspace',
      getWorkspaceHref(),
    )
    : [
        renderKeyValueCard('Workspace', [
          { label: 'Workspace ID', value: workspace.workspaceId || 'Pending' },
          { label: 'Business', value: workspace.businessName },
          { label: 'Timezone', value: workspace.timezone },
          { label: 'Currency', value: workspace.currency },
        ]),
        renderKeyValueCard('Latest Deployment', [
          { label: 'Status', value: formatStatusLabel(deployment.status) },
          { label: 'Progress', value: deployment.percent ? `${deployment.percent}%` : '—' },
          { label: 'Platforms', value: formatPlatforms(state.platforms) },
          { label: 'Domain', value: deployment.domain?.liveDomain || '—' },
        ]),
      ].join(''),
  ].filter(Boolean).join('');
}

function renderApps() {
  const container = document.getElementById('apps-list');
  if (!state.apps.length) {
    container.innerHTML = renderEmptyCard(
      'No apps yet',
      'Generate an app from the homepage. Once created, it will sync to this workspace.',
      'Go to Homepage',
      getCreateAppHref(),
      'Open Workspace',
      getWorkspaceHref(),
    );
    return;
  }

  container.innerHTML = state.apps.map((app) => `
    <article class="dashboard-card">
      <div class="dashboard-card__header">
        <div>
          <p class="dashboard-card__eyebrow">${app.isPrimary ? 'Primary App' : 'Application'}</p>
          <h3>${escapeHtml(app.appName)}</h3>
        </div>
        ${statusBadge(app.deploymentStatus || app.status)}
      </div>
      <p class="card-copy">${escapeHtml(app.prompt || 'Imported from your generated preview.')}</p>
      <div class="dashboard-list">
        <div class="metric-tile"><span>Template</span><strong>${escapeHtml(app.selectedTemplate || 'Business Starter')}</strong></div>
        <div class="metric-tile"><span>Preview</span><strong>${escapeHtml(app.previewUrl ? truncateUrl(app.previewUrl) : 'Not available')}</strong></div>
        <div class="metric-tile"><span>Live URL</span><strong>${escapeHtml(app.liveUrl ? truncateUrl(app.liveUrl) : 'Not deployed')}</strong></div>
        <div class="metric-tile"><span>Workspace</span><strong>${escapeHtml(state.workspace.workspaceName)}</strong></div>
      </div>
      <div class="dashboard-card__actions">
        <a class="btn btn--primary" href="${escapeHtml(getWorkspaceHref())}">Open Workspace</a>
        <a class="btn btn--secondary" href="${escapeHtml(getCreateAppHref())}">Create New App</a>
        ${app.liveUrl ? `<a class="btn btn--ghost" href="${escapeHtml(app.liveUrl)}" target="_blank" rel="noopener noreferrer">Visit Live App</a>` : ''}
      </div>
    </article>
  `).join('');
}

function renderDeployments() {
  const container = document.getElementById('deployments-list');
  if (!state.deployments.length) {
    container.innerHTML = renderEmptyCard(
      'No deployments yet',
      'Open your preview workspace to continue building, or start a new app from the homepage.',
      'Open Workspace',
      getWorkspaceHref(),
      'Go to Homepage',
      getCreateAppHref(),
    );
    return;
  }

  container.innerHTML = state.deployments.map((deployment) => `
    <article class="dashboard-card">
      <div class="dashboard-card__header">
        <div>
          <p class="dashboard-card__eyebrow">Deployment</p>
          <h3>${escapeHtml(deployment.id || 'Deployment')}</h3>
        </div>
        ${statusBadge(deployment.status)}
      </div>
      ${deployment.percent ? renderProgressBar(deployment.percent, 'Provisioning progress') : ''}
      <div class="dashboard-list">
        <div class="metric-tile"><span>Progress</span><strong>${deployment.percent ? `${deployment.percent}%` : '—'}</strong></div>
        <div class="metric-tile"><span>Started</span><strong>${escapeHtml(deployment.startedAt || '—')}</strong></div>
        <div class="metric-tile"><span>Platforms</span><strong>${escapeHtml(formatPlatforms(deployment.platforms))}</strong></div>
        <div class="metric-tile"><span>Domain</span><strong>${escapeHtml(deployment.domain?.liveDomain || '—')}</strong></div>
      </div>
      <div class="dashboard-card__actions">
        ${(deployment.artifacts?.liveUrl || deployment.artifacts?.websiteUrl) ? `<a class="btn btn--primary" href="${escapeHtml(deployment.artifacts.liveUrl || deployment.artifacts.websiteUrl)}" target="_blank" rel="noopener noreferrer">Open Website</a>` : ''}
        <a class="btn btn--secondary" href="${escapeHtml(getWorkspaceHref())}">Open Workspace</a>
        ${deployment.status && !globalThis.ZapporaDeployAPI?.isDeploymentComplete?.(deployment.status) ? '<button type="button" class="btn btn--ghost" data-action="refresh-deployment">Refresh Status</button>' : ''}
      </div>
    </article>
  `).join('');
}

function renderBilling() {
  const billing = state.billing;
  const priceDisplay = billing.priceLabel
    ? `${billing.priceLabel}${billing.period || '/month'}`
    : billing.price
      ? `₹${billing.price}/month`
      : 'Not selected';

  document.getElementById('billing-panel').innerHTML = `
    <article class="dashboard-card">
      <p class="dashboard-card__eyebrow">Current Plan</p>
      <h3>${escapeHtml(billing.planName || 'No active plan')}</h3>
      <div class="plan-highlight">
        <strong>${escapeHtml(priceDisplay)}</strong>
      </div>
      <div class="dashboard-list">
        <div class="metric-tile"><span>Plan ID</span><strong>${escapeHtml(billing.planId || '—')}</strong></div>
        <div class="metric-tile"><span>Payment Method</span><strong>${escapeHtml(billing.paymentMethod || 'Not configured')}</strong></div>
        <div class="metric-tile"><span>Payment Status</span><strong>${escapeHtml(billing.paymentStatus || (billing.planId ? 'Trial / Pending' : '—'))}</strong></div>
        <div class="metric-tile"><span>Trial</span><strong>${billing.trialDays || 14}-day trial</strong></div>
        <div class="metric-tile"><span>Coupon</span><strong>${escapeHtml(billing.coupon || 'No coupon applied')}</strong></div>
      </div>
      <div class="dashboard-card__actions">
        <a class="btn btn--primary" href="${escapeHtml(getPricingHref())}">Change Plan</a>
        <a class="btn btn--secondary" href="${escapeHtml(getHomeHref())}">Back to Homepage</a>
      </div>
    </article>
    <article class="dashboard-card">
      <p class="dashboard-card__eyebrow">Invoices</p>
      <h3>Billing history</h3>
      <p class="card-copy">Invoices and GST-ready receipts will appear here after your first paid cycle.</p>
    </article>
  `;
}

function populateSettingsForm() {
  const form = document.getElementById('settings-form');
  if (!form || !state) return;
  const workspace = state.workspace;
  const organization = state.organization;

  form.workspaceName.value = workspace.workspaceName || '';
  form.businessName.value = workspace.businessName || '';
  form.country.value = workspace.country || '';
  form.timezone.value = workspace.timezone || '';
  form.currency.value = workspace.currency || '';
  form.language.value = workspace.language || '';
  form.phone.value = organization.phone || '';
  form.address.value = organization.address || '';
}

function invalidateRenderedSections() {
  renderedSections.clear();
}

async function reloadState() {
  state = loadWorkspaceState();
  invalidateRenderedSections();
  renderSidebar();
  bindTopbarActions();
  navigateTo(activeSection, false);
}

async function refreshDeploymentStatus() {
  const deploymentId = state?.deployment?.id;
  if (!deploymentId) return;
  try {
    await refreshDeploymentFromApi(deploymentId);
    await reloadState();
    if (globalThis.ZapporaDeployAPI?.isDeploymentComplete?.(state.deployment.status)) stopDeploymentPolling();
  } catch (error) {
    console.warn('[Dashboard] Could not refresh deployment status:', error);
  }
}

function stopDeploymentPolling() {
  if (deploymentPoll) {
    clearInterval(deploymentPoll);
    deploymentPoll = null;
  }
}

function startDeploymentPolling() {
  const deploymentId = state?.deployment?.id;
  if (!deploymentId || globalThis.ZapporaDeployAPI?.isDeploymentComplete?.(state.deployment.status)) return;
  stopDeploymentPolling();
  deploymentPoll = window.setInterval(() => refreshDeploymentStatus(), 5000);
}

function bindDeploymentActions() {
  document.getElementById('deployments-list')?.addEventListener('click', (event) => {
    const button = event.target.closest('[data-action="refresh-deployment"]');
    if (!button) return;
    event.preventDefault();
    refreshDeploymentStatus();
  });
}

function bindSettingsForm() {
  const form = document.getElementById('settings-form');
  if (!form) return;
  populateSettingsForm();

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const status = document.getElementById('settings-status');
    const payload = {
      workspaceName: form.workspaceName.value.trim(),
      businessName: form.businessName.value.trim(),
      country: form.country.value.trim(),
      timezone: form.timezone.value.trim(),
      currency: form.currency.value.trim(),
      language: form.language.value.trim(),
      phone: form.phone.value.trim(),
      address: form.address.value.trim(),
      website: state.organization.website || '',
      gstNumber: state.organization.gstNumber || '',
    };

    updateWorkspaceSettings(payload);
    status.textContent = 'Settings saved successfully.';
    await reloadState();
    setTimeout(() => { status.textContent = ''; }, 2500);
  });
}

function bindSupportLinks() {
  document.querySelectorAll('.support-list a[href^="#"]').forEach((link) => {
    link.addEventListener('click', (event) => {
      event.preventDefault();
      navigateTo(link.getAttribute('href'), true);
    });
  });
}

function bindLogout() {
  document.getElementById('dashboard-logout').addEventListener('click', () => {
    AuthService.logout();
    window.location.assign(getHomeHref());
  });
}

function renderAll() {
  renderSidebar();
  bindTopbarActions();
  const initialSection = normalizeSection(window.location.hash || 'overview');
  renderedSections.clear();
  if (initialSection === 'overview') {
    renderOverview();
    renderedSections.add('overview');
  } else {
    renderSection(initialSection);
    renderedSections.add(initialSection);
  }
  bindSupportLinks();
  navigateTo(initialSection, false);
}

function refreshSupportLinks() {
  const supportLink = document.getElementById('support-email-link');
  if (supportLink && state?.workspace?.workspaceName) {
    const subject = encodeURIComponent(`Zappora Support - ${state.workspace.workspaceName}`);
    supportLink.href = `mailto:support@zappora.co?subject=${subject}`;
  }
}

function stopPlatformAdminPolling() {
  if (platformAdminPoll) {
    clearInterval(platformAdminPoll);
    platformAdminPoll = null;
  }
}

function startPlatformAdminPolling() {
  if (!platformAdminAccess?.allowed) return;
  stopPlatformAdminPolling();
  platformAdminPoll = window.setInterval(() => {
    if (activeSection === 'platform-admin') refreshPlatformBi(true);
  }, 30000);
}

function showDashboardBootError(error) {
  const panel = document.getElementById('overview-cards') || document.querySelector('.dashboard-main');
  if (!panel) return;
  const message = document.createElement('article');
  message.className = 'dashboard-card dashboard-grid--full';
  message.innerHTML = `
    <p class="dashboard-card__eyebrow">Dashboard error</p>
    <h3>We could not load your workspace</h3>
    <p class="card-copy">${escapeHtml(error?.message || 'Unknown error')}</p>
    <div class="dashboard-card__actions">
      <button type="button" class="btn btn--primary" onclick="window.location.reload()">Reload</button>
    </div>`;
  panel.prepend(message);
}

function init() {
  if (!requireAuthentication()) return;

  if (normalizeSection(window.location.hash) === 'platform-admin') {
    window.location.replace(getAdminConsoleHref());
    return;
  }

  try {
  if (window.ZapporaDeployAPI?.setAuthTokenProvider) {
    window.ZapporaDeployAPI.setAuthTokenProvider(() => AuthService.getApiToken());
  }

  state = loadWorkspaceState();
  bindSettingsForm();
  bindLogout();
  bindDeploymentActions();
  renderAll();
  refreshSupportLinks();
  startDeploymentPolling();
  if (!state?.deployment?.id) {
    hydrateDeploymentFromServer()
      .then((deployment) => (deployment ? reloadState().then(startDeploymentPolling) : null))
      .catch((error) => console.warn('[Dashboard] Could not load deployments from server:', error));
  }

  verifyPlatformAdminAccess(getSessionUser()).then((access) => {
    platformAdminAccess = access;
    renderSidebar();
    if (access.allowed) {
      renderedSections.delete('overview');
      renderOverview();
      renderedSections.add('overview');
    }
  });

  window.addEventListener('hashchange', () => {
    navigateTo(window.location.hash, false);
  });

  window.addEventListener('beforeunload', () => {
    stopDeploymentPolling();
    stopPlatformAdminPolling();
  });
  } catch (error) {
    console.error('[Dashboard] init failed:', error);
    showDashboardBootError(error);
  }
}

init();
