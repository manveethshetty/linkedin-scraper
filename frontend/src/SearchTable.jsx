import { useCallback, useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { apiRequest, deleteSearch } from './api.js';
import { DeleteButton, EmptyState, ErrorState, shouldOpenRow, SkeletonRows, StatusBadge } from './components.jsx';
import { ACTIVE_STATUSES, locationLabel, relativeTime } from './format.js';
import { useWorkspace } from './workspace.jsx';

/** Saved searches, newest run first: loading, error and empty states included. */
export function useSearches() {
  const [searches, setSearches] = useState(null);
  const [error, setError] = useState('');
  const load = useCallback(() => {
    setError('');
    apiRequest('/api/searches')
      .then((payload) => setSearches(payload.searches))
      .catch((requestError) => setError(requestError.message));
  }, []);
  useEffect(() => {
    load();
  }, [load]);
  return { searches, setSearches, error, reload: load };
}

export default function SearchTable({ searches, error, onRetry, onDeleted, limit, emptyText }) {
  const navigate = useNavigate();
  const { refresh } = useWorkspace();

  if (error) return <ErrorState message={`Could not load searches. ${error}`} onRetry={onRetry} />;
  if (searches === null) return <SkeletonRows rows={limit || 5} columns={4} />;
  if (!searches.length) {
    return <EmptyState title="No searches yet">{emptyText || 'Searches you run appear here.'}</EmptyState>;
  }

  const rows = limit ? searches.slice(0, limit) : searches;
  return (
    <div className="table-wrap table-wrap-menus">
      <table className="data-table stack-table">
        <thead>
          <tr>
            <th scope="col">Role</th>
            <th scope="col">Location</th>
            <th scope="col" className="col-num">Matches</th>
            <th scope="col">Status</th>
            <th scope="col">Last run</th>
            <th scope="col" className="col-menu"><span className="visually-hidden">Actions</span></th>
          </tr>
        </thead>
        <tbody>
          {rows.map((search) => {
            const role = search.criteria.technical_role;
            const running = ACTIVE_STATUSES.includes(search.run?.status);
            const href = `/search/${search.search_id}`;
            return (
              <tr
                key={search.search_id}
                className="is-clickable"
                onClick={(event) => {
                  if (shouldOpenRow(event)) navigate(href);
                }}
              >
                <td className="cell-main">
                  <Link className="person-name" to={href}>{role}</Link>
                </td>
                <td data-label="Location">{locationLabel(search.criteria.work_location)}</td>
                <td data-label="Matches" className="col-num num">{search.candidate_count}</td>
                <td data-label="Status"><StatusBadge status={search.run?.status} /></td>
                <td data-label="Last run" className="muted nowrap">
                  {search.run ? relativeTime(search.run.finished_at || search.run.started_at || search.run.created_at) || '—' : '—'}
                </td>
                <td className="col-menu">
                  <DeleteButton
                    label={`Delete the ${role} search`}
                    confirmText={`Delete the ${role} search in ${locationLabel(search.criteria.work_location)} from history? Candidates stay, but their ${role} scores are removed if no other search uses this role.`}
                    disabled={running}
                    disabledReason="Wait for the search to finish before deleting it."
                    onConfirm={async () => {
                      await deleteSearch(search.search_id);
                      onDeleted(search.search_id);
                      refresh();
                    }}
                  />
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
