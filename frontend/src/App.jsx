import { Navigate, Route, Routes } from 'react-router-dom';
import CandidateDetails from './pages/CandidateDetails.jsx';
import SearchPage from './pages/SearchPage.jsx';
import SearchResults from './pages/SearchResults.jsx';

export default function App() {
  return (
    <div className="app-shell">
      <header className="topbar">
        <a className="brand" href="/">
          <span className="brand-mark" aria-hidden="true">A</span>
          <span>Talent<span className="brand-light">Scout</span></span>
        </a>
        <span className="topbar-label">AI Recruiter</span>
      </header>
      <main className="page-container">
        <Routes>
          <Route path="/" element={<SearchPage />} />
          <Route path="/search/:searchId" element={<SearchResults />} />
          <Route path="/candidates/:candidateId" element={<CandidateDetails />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>
    </div>
  );
}
