import { useCallback, useEffect, useState } from 'react';
import { apiRequest } from './api.js';

/** The Role Master's roles, departments and counts. */
export function useRoles({ includeArchived = false } = {}) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');

  const reload = useCallback(() => {
    setError('');
    const query = includeArchived ? '?include_archived=1' : '';
    return apiRequest(`/api/roles${query}`)
      .then((payload) => setData(payload))
      .catch((requestError) => setError(requestError.message));
  }, [includeArchived]);

  useEffect(() => {
    reload();
  }, [reload]);

  return {
    roles: data?.roles ?? null,
    departments: data?.departments ?? [],
    activeCount: data?.active_count ?? null,
    archivedCount: data?.archived_count ?? 0,
    error,
    reload,
    setData,
  };
}

const fold = (text) => String(text || '').trim().toLowerCase().replace(/\s+/g, ' ');

/** The role whose name is exactly this text, ignoring case and spacing. */
export function findRole(roles, name) {
  const key = fold(name);
  if (!key || !roles) return null;
  return roles.find((role) => fold(role.name) === key) || null;
}

/**
 * Roles matching what was typed, best first: the name, then a related title,
 * then a keyword (so "selenium" finds Automation Test Engineer). Each match
 * says why it matched when it was not by name.
 */
export function matchRoles(roles, text, limit = 8) {
  const query = fold(text);
  if (!roles || !query) return [];
  // One or two letters match only at the start of a word: "ai" finds AI
  // Engineer, not Mainframe or Blockchain.
  const loose = query.length >= 3;
  const hits = (value) => {
    const folded = fold(value);
    return wordStarts(folded, query) || (loose && folded.includes(query));
  };
  const scored = [];
  for (const role of roles) {
    const name = fold(role.name);
    let rank = null;
    let reason = '';
    if (name === query) rank = 0;
    else if (name.startsWith(query)) rank = 1;
    else if (wordStarts(name, query)) rank = 2;
    else if (loose && name.includes(query)) rank = 3;
    else {
      const title = role.titles.find(hits);
      if (title) {
        rank = 4;
        reason = title;
      } else {
        const keyword = role.keywords.find(hits);
        if (keyword) {
          rank = 5;
          reason = keyword;
        }
      }
    }
    if (rank !== null) scored.push({ role, rank, reason });
  }
  scored.sort((a, b) => a.rank - b.rank || a.role.name.localeCompare(b.role.name));
  return scored.slice(0, limit);
}

/** Whether any word of `text` (split on spaces and / . -) starts with `query`. */
function wordStarts(text, query) {
  if (text.startsWith(query)) return true;
  return text.split(/[\s/.\-]+/).some((word) => word.startsWith(query));
}

/**
 * Roles grouped by department, for browsing the whole list: departments in
 * the order given (the Role Master's), then any others; roles A–Z.
 */
export function groupRoles(roles, departments = []) {
  if (!roles) return [];
  const order = [...departments];
  for (const role of roles) if (!order.includes(role.department)) order.push(role.department);
  return order
    .map((department) => ({
      department,
      roles: roles
        .filter((role) => role.department === department)
        .sort((a, b) => a.name.localeCompare(b.name)),
    }))
    .filter((group) => group.roles.length);
}

/** Titles a recruiter can tick for a role: its own variants, then related roles. */
export function titleOptions(role) {
  if (!role) return [];
  const seen = new Set([fold(role.name)]);
  const options = [];
  for (const title of [...role.titles, ...role.related]) {
    if (!seen.has(fold(title))) {
      seen.add(fold(title));
      options.push(title);
    }
  }
  return options;
}

export function createRole(role) {
  return apiRequest('/api/roles', { method: 'POST', body: JSON.stringify(role) });
}

export function updateRole(roleId, changes) {
  return apiRequest(`/api/roles/${encodeURIComponent(roleId)}`, { method: 'PATCH', body: JSON.stringify(changes) });
}

export function setRoleArchived(roleId, archived) {
  return apiRequest(`/api/roles/${encodeURIComponent(roleId)}/${archived ? 'archive' : 'restore'}`, { method: 'POST' });
}

/** Related LinkedIn titles from Gemini, for a role that is not in the list. */
export function suggestTitles(name) {
  return apiRequest('/api/roles/suggest', { method: 'POST', body: JSON.stringify({ name }) }).then((payload) => payload.titles);
}
