import SearchTable, { useSearches } from '../SearchTable.jsx';
import { plural } from '../format.js';

export default function HistoryPage() {
  const { searches, setSearches, error, reload } = useSearches();
  return (
    <section aria-labelledby="history-title">
      <header className="page-header">
        <div>
          <h1 id="history-title">History</h1>
          <p className="page-sub">
            {searches ? `${plural(searches.length, 'saved search', 'saved searches')}, newest run first.` : 'Saved searches, newest run first.'}
          </p>
        </div>
      </header>
      <div className="panel">
        <SearchTable
          searches={searches}
          error={error}
          onRetry={reload}
          onDeleted={(id) => setSearches((current) => current.filter((search) => search.search_id !== id))}
          emptyText="Run a search from the Search page and it will be listed here."
        />
      </div>
    </section>
  );
}
