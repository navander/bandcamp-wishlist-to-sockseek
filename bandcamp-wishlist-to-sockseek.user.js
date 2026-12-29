// ==UserScript==
// @name         Bandcamp wishlist to Sockseek CSV
// @namespace    https://acido.tech/
// @version      1.0.2
// @description  Export a public Bandcamp wishlist as a Sockseek-compatible CSV
// @match        https://bandcamp.com/*/wishlist
// @run-at       document-idle
// ==/UserScript==

(function () {
  'use strict';

  const API = '/api/fancollection/1/wishlist_items';
  const REQUEST_INTERVAL = 3000;
  const MAX_429_RETRIES = 3;
  const BUTTON_LABEL = 'Export Sockseek CSV';
  let lastRequestAt = 0;

  function pauseForRateLimit() {
    const wait = REQUEST_INTERVAL - (Date.now() - lastRequestAt);
    return new Promise((resolve) => {
      setTimeout(() => {
        lastRequestAt = Date.now();
        resolve();
      }, Math.max(wait, 0));
    });
  }

  function retryAfterMs(value) {
    const header = /^retry-after:\s*(.+)$/im.exec(String(value || ''));
    const retryAfter = header ? header[1].trim() : String(value || '').trim();
    if (!retryAfter) {
      return null;
    }
    const seconds = Number(retryAfter);
    if (Number.isFinite(seconds)) {
      return Math.max(0, seconds * 1000);
    }
    const timestamp = Date.parse(retryAfter);
    return Number.isNaN(timestamp) ? null : Math.max(0, timestamp - Date.now());
  }

  async function waitAfterRateLimit(retryAfter, attempt) {
    const delay = retryAfterMs(retryAfter) ?? Math.min(60000 * (2 ** attempt), 600000);
    button.textContent = `Rate limited; retrying in ${Math.ceil(delay / 1000)}s`;
    await new Promise((resolve) => setTimeout(resolve, delay));
  }

  function readPageData() {
    const element = document.querySelector('#pagedata');
    if (!element?.dataset.blob) {
      throw new Error('Bandcamp wishlist data was not found. Reload the wishlist page.');
    }
    return JSON.parse(element.dataset.blob);
  }

  function wishlistItem(item, pageUrl) {
    if (!item || typeof item !== 'object') {
      throw new Error(`Unexpected wishlist item at ${pageUrl}`);
    }
    const url = item.item_url || item.url;
    if (typeof url !== 'string' || !item.band_name || !item.item_title) {
      throw new Error(`Wishlist item is missing its URL, artist, or title at ${pageUrl}`);
    }
    const path = new URL(url).pathname;
    let type = null;
    if (item.item_type === 'album' || item.item_type === 'a') {
      type = 'album';
    } else if (item.item_type === 'track' || item.item_type === 't') {
      type = 'track';
    } else if (path.startsWith('/album/')) {
      type = 'album';
    } else if (path.startsWith('/track/')) {
      type = 'track';
    }
    return { ...item, item_url: url, wishlistType: type };
  }

  async function readAllWishlistItems(pageData) {
    const pageUrl = window.location.href;
    const cache = pageData.item_cache?.wishlist;
    if (!cache || typeof cache !== 'object') {
      throw new Error('No public wishlist items were found on this page.');
    }

    const items = Object.values(cache).map((item) => wishlistItem(item, pageUrl));
    const wishlist = pageData.wishlist_data;
    if (!wishlist || items.length >= wishlist.item_count) {
      return items;
    }

    const fanId = pageData.fan_data?.fan_id;
    let token = wishlist.last_token;
    const batchSize = wishlist.batch_size;
    if (!Number.isInteger(fanId) || typeof token !== 'string' || !token) {
      throw new Error('Wishlist pagination data is incomplete.');
    }
    if (!Number.isInteger(batchSize) || batchSize < 1) {
      throw new Error('Bandcamp returned an invalid wishlist batch size.');
    }

    while (items.length < wishlist.item_count) {
      let response;
      for (let attempt = 0; ; attempt += 1) {
        await pauseForRateLimit();
        response = await fetch(API, {
          method: 'POST',
          credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            fan_id: fanId,
            older_than_token: token,
            count: batchSize,
          }),
        });
        if (response.status !== 429) {
          break;
        }
        if (attempt >= MAX_429_RETRIES) {
          throw new Error('Bandcamp kept rate-limiting the wishlist API; stop and try again later.');
        }
        await waitAfterRateLimit(response.headers.get('Retry-After'), attempt);
      }
      const text = await response.text();
      if (!response.ok) {
        throw new Error(`Bandcamp wishlist request failed (HTTP ${response.status}).`);
      }
      if (text.toLowerCase().includes('client challenge')) {
        throw new Error('Bandcamp presented an anti-bot challenge. Complete it in this tab and retry.');
      }

      let batch;
      try {
        batch = JSON.parse(text);
      } catch {
        throw new Error('Bandcamp returned a non-JSON wishlist response.');
      }
      if (!Array.isArray(batch.items) || typeof batch.more_available !== 'boolean') {
        throw new Error('Bandcamp returned an unexpected wishlist response.');
      }
      items.push(...batch.items.map((item) => wishlistItem(item, pageUrl)));
      if (!batch.more_available) {
        break;
      }
      if (typeof batch.last_token !== 'string' || !batch.last_token || batch.last_token === token) {
        throw new Error('Bandcamp wishlist pagination did not advance.');
      }
      token = batch.last_token;
      button.textContent = `Loading wishlist (${items.length}/${wishlist.item_count})`;
    }

    if (items.length < wishlist.item_count) {
      throw new Error(`Bandcamp returned ${items.length} of ${wishlist.item_count} wishlist items.`);
    }
    return items;
  }

  function normalize(value) {
    return String(value || '').trim().replace(/\s+/g, ' ').toLocaleLowerCase();
  }

  function csvRowForItem(item) {
    if (item.wishlistType === 'track') {
      return {
        artist: item.band_name,
        title: item.item_title,
        album: item.album_title || '',
      };
    }
    if (item.wishlistType !== 'album') {
      return null;
    }
    return {
      artist: item.band_name,
      title: '',
      album: item.item_title,
    };
  }

  function toCsv(rows) {
    const quote = (value) => `"${String(value || '').replace(/"/g, '""')}"`;
    return [
      ['Artist', 'Title', 'Album'].map(quote).join(','),
      ...rows.map((row) => [row.artist, row.title, row.album].map(quote).join(',')),
    ].join('\r\n') + '\r\n';
  }

  function downloadCsv(rows, username) {
    const slug = String(username || 'bandcamp').replace(/[^a-z0-9-]+/gi, '-').replace(/^-|-$/g, '');
    const blob = new Blob([toCsv(rows)], { type: 'text/csv;charset=utf-8' });
    const objectUrl = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = objectUrl;
    link.download = `sockseek-wishlist-${slug || 'bandcamp'}.csv`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(objectUrl), 60000);
  }

  const button = document.createElement('button');
  button.textContent = BUTTON_LABEL;
  button.title = 'Export wishlisted songs for Sockseek';
  button.style.cssText = [
    'position:fixed',
    'right:16px',
    'bottom:16px',
    'z-index:999999',
    'padding:10px 14px',
    'border:0',
    'border-radius:4px',
    'background:#1da0c3',
    'color:#fff',
    'font:600 14px sans-serif',
    'cursor:pointer',
  ].join(';');

  button.addEventListener('click', async () => {
    button.disabled = true;
    try {
      const data = readPageData();
      const items = await readAllWishlistItems(data);
      const rows = [];
      const seen = new Set();
      let skipped = 0;
      let albums = 0;
      let tracks = 0;
      for (const item of items) {
        const row = csvRowForItem(item);
        if (!row) {
          skipped += 1;
          continue;
        }
        const key = [row.artist, row.title, row.album].map(normalize).join('\0');
        if (seen.has(key)) continue;
        seen.add(key);
        rows.push(row);
        if (row.title) tracks += 1;
        else albums += 1;
      }
      if (!rows.length) {
        throw new Error('No songs or albums were found in this wishlist.');
      }
      downloadCsv(rows, data.fan_data?.username);
      button.textContent = `Downloaded ${albums} albums, ${tracks} tracks`;
      button.title = skipped ? `Skipped ${skipped} unsupported wishlist items.` : BUTTON_LABEL;
      if (skipped) {
        console.warn(`Sockseek export skipped ${skipped} unsupported wishlist items.`);
      }
    } catch (error) {
      console.error('Bandcamp wishlist export failed:', error);
      button.textContent = 'Export failed — see details';
      button.title = error.message || String(error);
    } finally {
      button.disabled = false;
    }
  });

  document.body.appendChild(button);
})();
