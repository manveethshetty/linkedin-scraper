import { createContext, useCallback, useContext, useEffect, useState } from 'react';
import { useLocation } from 'react-router-dom';
import { apiRequest } from './api.js';

const WorkspaceContext = createContext({ counts: {}, refresh: () => {} });

/**
 * Sidebar numbers: active candidates, saved searches, Role Master roles and
 * profiles fetched today. Refreshed on every route change and when a page changes data.
 */
export function WorkspaceProvider({ children }) {
  const location = useLocation();
  const [counts, setCounts] = useState({});

  const refresh = useCallback(() => {
    // Each number is optional: a failed request leaves that number out.
    apiRequest('/api/candidates')
      .then((payload) => setCounts((current) => ({ ...current, candidates: payload.pool_size })))
      .catch(() => {});
    apiRequest('/api/searches')
      .then((payload) => setCounts((current) => ({ ...current, searches: payload.searches.length })))
      .catch(() => {});
    apiRequest('/api/roles')
      .then((payload) => setCounts((current) => ({ ...current, roles: payload.active_count })))
      .catch(() => {});
    apiRequest('/api/scraper/status')
      .then((payload) => setCounts((current) => ({ ...current, profilesToday: payload.profiles_used_today })))
      .catch(() => {});
  }, []);

  useEffect(() => {
    refresh();
  }, [location.pathname, refresh]);

  return (
    <WorkspaceContext.Provider value={{ counts, refresh }}>
      {children}
    </WorkspaceContext.Provider>
  );
}

export function useWorkspace() {
  return useContext(WorkspaceContext);
}
