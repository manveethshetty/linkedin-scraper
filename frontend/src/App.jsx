import { useEffect } from 'react';
import { Link, Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import { BriefcaseIcon, HistoryIcon, SearchIcon, UsersIcon } from './components.jsx';
import CandidateBank from './pages/CandidateBank.jsx';
import CandidateDetails from './pages/CandidateDetails.jsx';
import HistoryPage from './pages/HistoryPage.jsx';
import RoleMaster from './pages/RoleMaster.jsx';
import SearchPage from './pages/SearchPage.jsx';
import SearchResults from './pages/SearchResults.jsx';
import { useWorkspace, WorkspaceProvider } from './workspace.jsx';

// Which nav item a path belongs to: a search's results sit under Search, a
// candidate's profile under Candidates.
const NAV = [
  { to: '/', label: 'Search', icon: SearchIcon, match: (path) => path === '/' || path.startsWith('/search/') },
  {
    to: '/candidate-bank',
    label: 'Candidates',
    icon: UsersIcon,
    count: 'candidates',
    match: (path) => path.startsWith('/candidate-bank') || path.startsWith('/candidates/'),
  },
  { to: '/roles', label: 'Role Master', icon: BriefcaseIcon, count: 'roles', match: (path) => path.startsWith('/roles') },
  { to: '/history', label: 'History', icon: HistoryIcon, count: 'searches', match: (path) => path.startsWith('/history') },
];

function Sidebar() {
  const { pathname } = useLocation();
  const { counts } = useWorkspace();
  return (
    <aside className="sidebar">
      <Link className="brand" to="/">TalentScout</Link>
      <nav className="nav" aria-label="Main">
        {NAV.map(({ to, label, icon: NavIcon, count, match }) => {
          const active = match(pathname);
          return (
            <Link key={to} to={to} className={`nav-link${active ? ' is-active' : ''}`} aria-current={active ? 'page' : undefined}>
              <NavIcon />
              <span>{label}</span>
              {count && counts[count] != null && <span className="nav-count">{counts[count]}</span>}
            </Link>
          );
        })}
      </nav>
      {counts.profilesToday != null && (
        <p className="sidebar-foot">
          <strong>{counts.profilesToday}</strong> {counts.profilesToday === 1 ? 'profile' : 'profiles'} visited today
        </p>
      )}
    </aside>
  );
}

/** Old "/#history" links open the History page. */
function HashRedirect() {
  const location = useLocation();
  const navigate = useNavigate();
  useEffect(() => {
    if (location.pathname === '/' && location.hash === '#history') navigate('/history', { replace: true });
  }, [location, navigate]);
  return null;
}

export default function App() {
  return (
    <WorkspaceProvider>
      <div className="app-shell">
        <a className="skip-link" href="#main">Skip to content</a>
        <Sidebar />
        <main className="page" id="main">
          <HashRedirect />
          <Routes>
            <Route path="/" element={<SearchPage />} />
            <Route path="/history" element={<HistoryPage />} />
            <Route path="/roles" element={<RoleMaster />} />
            <Route path="/search/:searchId" element={<SearchResults />} />
            <Route path="/candidate-bank" element={<CandidateBank />} />
            <Route path="/candidates/:candidateId" element={<CandidateDetails />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </main>
      </div>
    </WorkspaceProvider>
  );
}
