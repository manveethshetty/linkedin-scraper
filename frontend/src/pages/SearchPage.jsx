import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { apiRequest } from '../api.js';

export default function SearchPage() {
  const navigate = useNavigate();
  const [technicalRole, setTechnicalRole] = useState('');
  const [minimumExperience, setMinimumExperience] = useState('0');
  const [workLocation, setWorkLocation] = useState('Mangaluru');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  async function handleSubmit(event) {
    event.preventDefault();
    setLoading(true);
    setError('');
    try {
      const result = await apiRequest('/api/search', {
        method: 'POST',
        body: JSON.stringify({
          technical_role: technicalRole.trim(),
          minimum_experience: Number(minimumExperience),
          work_location: workLocation,
        }),
      });
      navigate(`/search/${result.search_id}`);
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setLoading(false);
    }
  }

  return (
    <section className="search-page">
      <div className="eyebrow">CANDIDATE DISCOVERY</div>
      <h1>Find the right people.</h1>
      <p className="page-intro">
        Search qualified candidates by technical role, experience, and location.
      </p>

      <form className="search-form panel" onSubmit={handleSubmit}>
        <label className="field">
          <span>Technical role</span>
          <input
            autoFocus
            required
            value={technicalRole}
            onChange={(event) => setTechnicalRole(event.target.value)}
            placeholder="e.g. Machine Learning Engineer"
          />
        </label>

        <label className="field">
          <span>Minimum experience (years)</span>
          <input
            type="number"
            min="0"
            step="0.5"
            required
            value={minimumExperience}
            onChange={(event) => setMinimumExperience(event.target.value)}
          />
        </label>

        <label className="field">
          <span>Work location</span>
          <select
            value={workLocation}
            onChange={(event) => setWorkLocation(event.target.value)}
          >
            <option value="Mangaluru">Mangaluru</option>
            <option value="Udupi">Udupi</option>
            <option value="Both">Both</option>
          </select>
        </label>

        {error && <p className="form-error" role="alert">{error}</p>}
        <button className="primary-button search-button" type="submit" disabled={loading}>
          {loading ? 'Searching…' : 'Search candidates'}
          {!loading && <span aria-hidden="true">→</span>}
        </button>
      </form>
    </section>
  );
}
