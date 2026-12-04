// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
// Network-only navigation. No CacheStorage, IndexedDB, background requests or
// cached API responses. A disconnected install shows only this public message.
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));
self.addEventListener('fetch', event => {
  const url = new URL(event.request.url);
  if (event.request.mode !== 'navigate' || url.origin !== self.location.origin || url.pathname !== '/pocket') return;
  event.respondWith(fetch(event.request, {cache:'no-store',signal:AbortSignal.timeout(8000)}).catch(() => new Response(
    '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Asterielle offline</title><h1>Observatory unavailable</h1><p>Reconnect to your private network or VPN and reopen Pocket Observatory.</p><a href="/pocket">Retry</a></html>',
    {headers:{'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store',
      'Content-Security-Policy':"default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"}})));
});
