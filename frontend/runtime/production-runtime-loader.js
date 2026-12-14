/**
 * Zappora Production Runtime Loader — loads full Layer 2 stack for live apps.
 */
(function (global) {
  'use strict';
  const base = (() => {
    const scripts = document.querySelectorAll('script[src*="production-runtime-loader"]');
    const src = scripts[scripts.length - 1]?.src || '';
    const match = src.match(/^(.*\/runtime)\//);
    return match ? match[1] : 'https://d1a9ighcp3dlyg.cloudfront.net/runtime';
  })();
  const v = 'v=20';
  const assets = [
    `${base}/production-shell.css?${v}`,
    `${base}/production-domain-packs.js?${v}`,
    `${base}/production-runtime.js?${v}`,
    `${base}/production-app-shell.js?${v}`,
    `${base}/production-site-bridge.js?${v}`,
  ];

  function loadCss(href) {
    const link = document.createElement('link');
    link.rel = 'stylesheet';
    link.href = href;
    document.head.appendChild(link);
  }

  function loadScript(src) {
    return new Promise((resolve, reject) => {
      const s = document.createElement('script');
      s.src = src;
      s.async = false;
      s.onload = resolve;
      s.onerror = () => reject(new Error(`Failed to load ${src}`));
      document.head.appendChild(s);
    });
  }

  async function boot() {
    loadCss(assets[0]);
    for (let i = 1; i < assets.length; i += 1) {
      await loadScript(assets[i]);
    }
    if (global.ZapporaProductionSiteBridge?.init) {
      await global.ZapporaProductionSiteBridge.init();
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})(typeof window !== 'undefined' ? window : globalThis);
