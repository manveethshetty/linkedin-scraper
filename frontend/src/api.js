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

function postJson(path, body, method = 'POST') {
  return apiRequest(path, { method, body: JSON.stringify(body) });
}

export function rejectCandidates(candidateIds, reason = '') {
  return postJson('/api/candidates/reject', { candidate_ids: candidateIds, reason });
}

export function restoreCandidates(candidateIds) {
  return postJson('/api/candidates/restore', { candidate_ids: candidateIds });
}

/** Tag people; a tag without an id is created first (or reused by name). */
export async function applyTag(tag, candidateIds) {
  let target = tag;
  if (!target.id) {
    target = (await postJson('/api/tags', { name: tag.name })).tag;
  }
  await postJson(`/api/tags/${encodeURIComponent(target.id)}/candidates`, { candidate_ids: candidateIds });
  return target;
}

export function untag(tagId, candidateIds) {
  return postJson(`/api/tags/${encodeURIComponent(tagId)}/candidates`, { candidate_ids: candidateIds }, 'DELETE');
}

export function deleteTag(tagId) {
  return apiRequest(`/api/tags/${encodeURIComponent(tagId)}`, { method: 'DELETE' });
}
