import { Link, Navigate, NavLink, Route, Routes } from 'react-router-dom';
import { BrandMark, BriefcaseIcon, SearchIcon, UsersIcon } from './components.jsx';
import CandidateBank from './pages/CandidateBank.jsx';
import CandidateDetails from './pages/CandidateDetails.jsx';
import SearchPage from './pages/SearchPage.jsx';
import SearchResults from './pages/SearchResults.jsx';

export default function App() {
  return (
    <div className="app-shell">
      <a className="skip-link" href="#main">Skip to content</a>
      <aside className="topbar">
        <div className="topbar-inner">
          <Link className="brand" to="/" aria-label="TalentScout home">
            <BrandMark />
            <span className="brand-text">
              Talent<span>Scout</span>
            </span>
          </Link>
          <p className="brand-subtitle">Recruiting workspace</p>
          <span className="nav-caption">WORKSPACE</span>
          <nav aria-label="Main">
            <NavLink className="nav-link" to="/" end>
              <SearchIcon /> Dashboard
            </NavLink>
            <NavLink className="nav-link" to="/candidate-bank">
              <UsersIcon /> Candidate Bank
            </NavLink>
            <a className="nav-link" href="/#history"><BriefcaseIcon /> Search history</a>
          </nav>
          <div className="sidebar-foot">Find talent across Mangaluru and Udupi.</div>
        </div>
      </aside>
      <main className="page-container" id="main">
        <Routes>
          <Route path="/" element={<SearchPage />} />
          <Route path="/search/:searchId" element={<SearchResults />} />
          <Route path="/candidate-bank" element={<CandidateBank />} />
          <Route path="/candidates/:candidateId" element={<CandidateDetails />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>
    </div>
  );
}
