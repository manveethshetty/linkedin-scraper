const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || '';
const N8N_SEARCH_WEBHOOK_URL = import.meta.env.VITE_N8N_SEARCH_WEBHOOK_URL || '';

async function requestJson(url, options = {}) {
  const response = await fetch(url, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      ...options.headers,
    },
  });

  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(payload.error || `Request failed (${response.status}).`);
    error.status = response.status;
    throw error;
  }
  return payload;
}

export function apiRequest(path, options = {}) {
  return requestJson(`${API_BASE_URL}${path}`, options);
}

export function submitSearch(criteria) {
  return requestJson(
    N8N_SEARCH_WEBHOOK_URL || `${API_BASE_URL}/api/search`,
    {
      method: 'POST',
      body: JSON.stringify(criteria),
    },
  );
}
