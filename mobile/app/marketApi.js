import { API_URL } from './config.js';
import { getAuthHeaders } from './auth.js';

export const MARKET_CATEGORIES = [
  'All', 'Wheels & Tires', 'Lighting', 'Recovery', 'Interior', 'Exterior', 'Other',
];

export const MARKET_CONDITIONS = ['New', 'Like-new', 'Used', 'For parts'];

/** Full URL for a backend-served photo path like /uploads/marketplace/x.jpg */
export function photoUrl(path) {
  if (!path) return null;
  if (path.startsWith('http')) return path;
  return `${API_URL}${path}`;
}

const REQUEST_TIMEOUT_MS = 20000;

async function reqJson(path, options = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  try {
    const response = await fetch(`${API_URL}${path}`, {
      ...(options.body ? { method: options.method || 'POST' } : {}),
      ...options,
      signal: controller.signal,
      headers: await getAuthHeaders(),
    });
    if (!response.ok) {
      const text = await response.text().catch(() => '');
      throw new Error(text || `Request failed (${response.status})`);
    }
    return response.json();
  } catch (e) {
    if (e.name === 'AbortError') {
      throw new Error('Request timed out. Check your connection and try again.');
    }
    throw e;
  } finally {
    clearTimeout(timer);
  }
}

export function listMarketplace({ q = '', category = 'All', condition = '', includeSold = false, includeExpired = false, sellerId = null, lat = null, lng = null, radiusMiles = null, limit = 50, offset = 0 } = {}) {
  const params = new URLSearchParams({
    q, category, limit: String(limit), offset: String(offset),
  });
  if (includeSold) params.set('include_sold', 'true');
  if (includeExpired) params.set('include_expired', 'true');
  if (sellerId) params.set('seller_id', String(sellerId));
  if (lat != null && lng != null) { params.set('lat', String(lat)); params.set('lng', String(lng)); }
  if (radiusMiles != null) params.set('radius_miles', String(radiusMiles));
  if (condition) params.set('condition', condition);
  return reqJson(`/marketplace?${params.toString()}`);
}

export const listMyListings = (userId) =>
  listMarketplace({ sellerId: userId, includeSold: true, includeExpired: true, limit: 100 });

export const getListing = (id) => reqJson(`/marketplace/${id}`);

export async function createListing({ photoUris, title, price, description, contactInfo, category, condition, isObo, acceptsTrades }) {
  const uris = Array.isArray(photoUris) ? photoUris : [photoUris];
  const formData = new FormData();
  uris.forEach((uri) => {
    const filename = (uri.split('/').pop() || 'photo.jpg').split('?')[0];
    const match = /\.(\w+)$/.exec(filename);
    const type = match ? `image/${match[1].toLowerCase()}` : 'image/jpeg';
    // @ts-ignore - React Native FormData expects this specific structure
    formData.append('photos', { uri, name: filename, type });
  });
  formData.append('title', title);
  formData.append('price', String(price || 0));
  formData.append('description', description);
  formData.append('contact_info', contactInfo);
  formData.append('category', category && category !== 'All' ? category : 'Other');
  formData.append('is_obo', isObo ? 'true' : 'false');
  formData.append('accepts_trades', acceptsTrades ? 'true' : 'false');
  if (condition) formData.append('condition', condition);

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 60000);
  try {
    const response = await fetch(`${API_URL}/marketplace`, {
      method: 'POST',
      body: formData,
      signal: controller.signal,
      headers: await getAuthHeaders(false),
    });
    if (!response.ok) {
      const text = await response.text().catch(() => '');
      throw new Error(text || `Upload failed (${response.status})`);
    }
    return response.json();
  } catch (e) {
    if (e.name === 'AbortError') {
      throw new Error('Upload timed out. Check your connection and try again.');
    }
    throw e;
  } finally {
    clearTimeout(timer);
  }
}

export async function updateListing(id, { photoUris, title, price, description, contactInfo, category }) {
  const formData = new FormData();
  (Array.isArray(photoUris) ? photoUris : (photoUris ? [photoUris] : [])).forEach((uri) => {
    const filename = (uri.split('/').pop() || 'photo.jpg').split('?')[0];
    const match = /\.(\w+)$/.exec(filename);
    const type = match ? `image/${match[1].toLowerCase()}` : 'image/jpeg';
    // @ts-ignore - React Native FormData expects this specific structure
    formData.append('photos', { uri, name: filename, type });
  });
  formData.append('title', title);
  formData.append('price', String(price || 0));
  formData.append('description', description);
  formData.append('contact_info', contactInfo);
  formData.append('category', category && category !== 'All' ? category : 'Other');
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 60000);
  try {
    const response = await fetch(`${API_URL}/marketplace/${id}`, {
      method: 'PUT',
      body: formData,
      signal: controller.signal,
      headers: await getAuthHeaders(false),
    });
    if (!response.ok) {
      const text = await response.text().catch(() => '');
      throw new Error(text || `Update failed (${response.status})`);
    }
    return response.json();
  } catch (e) {
    if (e.name === 'AbortError') {
      throw new Error('Update timed out. Check your connection and try again.');
    }
    throw e;
  } finally {
    clearTimeout(timer);
  }
}

export const deleteListing = (id) =>
  reqJson(`/marketplace/${id}`, { method: 'DELETE' });

export const markListingSold = (id, sold = true) =>
  reqJson(`/marketplace/${id}/sold?sold=${sold ? 'true' : 'false'}`, { method: 'POST' });

export function getPriceHistory(category) {
  return reqJson(`/marketplace/price-history?category=${encodeURIComponent(category)}`);
}

export const listFavorites = () => reqJson('/marketplace/favorites');

export const favoriteListing = (id) =>
  reqJson(`/marketplace/${id}/favorite`, { method: 'POST' });

export const unfavoriteListing = (id) =>
  reqJson(`/marketplace/${id}/favorite`, { method: 'DELETE' });

export const updateListingPrice = (id, price) =>
  reqJson(`/marketplace/${id}/price`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ price }),
  });

export const listSavedSearches = () => reqJson('/marketplace/saved-searches');

export const saveSearch = (query, category) =>
  reqJson('/marketplace/saved-searches', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ query, category }),
  });

export const deleteSavedSearch = (id) =>
  reqJson(`/marketplace/saved-searches/${id}`, { method: 'DELETE' });

export const REPORT_REASONS = ['Scam', 'Inappropriate', 'Spam', 'Other'];

export const reportListing = (id, reason, note = '') =>
  reqJson(`/marketplace/${id}/report`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ reason, note }),
  });

export const repostListing = (id) =>
  reqJson(`/marketplace/${id}/repost`, { method: 'POST' });
