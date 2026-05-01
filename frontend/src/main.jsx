import React, { useMemo, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  CalendarDays,
  CheckCircle2,
  CloudSun,
  Download,
  Hotel,
  Loader2,
  Map,
  Plane,
  ShieldAlert,
  Wallet,
} from "lucide-react";

import { pdfUrl, planTrip } from "./services/api";
import "./styles.css";

const initialForm = {
  source: "BOM",
  destination: "MAA",
  start_date: "2026-06-10",
  end_date: "2026-06-12",
  budget: 36000,
  currency: "INR",
  travelers: 2,
  travel_type: "couple",
  hotel_preferences: "central boutique, high-rated",
  food_preferences: "vegetarian local food",
  transport_preferences: "flight with reasonable baggage",
  places_of_interest: "temples, beach, vegetarian food, local markets",
  luxury_preference: "balanced",
  return_trip: true,
  user_id: "demo-user",
};

const tabs = [
  ["overview", "Overview", CheckCircle2],
  ["transport", "Routes", Plane],
  ["hotels", "Hotels", Hotel],
  ["weather", "Weather", CloudSun],
  ["places", "Attractions", Map],
  ["itinerary", "Itinerary", CalendarDays],
  ["budget", "Budget", Wallet],
  ["food", "Food", CheckCircle2],
  ["safety", "Safety", ShieldAlert],
];

function Header() {
  return (
    <header className="site-header">
      <div className="brand">
        <div className="logo">VA</div>
        <div>
          <div style={{fontSize: '14px', fontWeight: 800}}>Voyage Atlas</div>
          <div style={{fontSize: '12px', color: 'rgba(255,255,255,0.9)'}}>Trip curator</div>
        </div>
      </div>
      <nav className="site-nav">
        <a href="#">Trips</a>
        <a href="#">Explore</a>
        <a href="#">Help</a>
      </nav>
    </header>
  );
}

function PlaceCard({ item }) {
  const title = item?.name || item?.title || 'Place';
  const desc = item?.description || item?.why || item?.content || '';
  const meta = [];
  if (item?.distance_from_center_km) meta.push(`${item.distance_from_center_km} km`);
  if (item?.type) meta.push(item.type.replaceAll('_', ' '));
  return (
    <article className="place-card">
      <div className="thumb" aria-hidden />
      <div className="place-body">
        <strong className="place-title">{title}</strong>
        {meta.length > 0 && <div className="place-meta">{meta.join(' · ')}</div>}
        <p className="place-desc">{desc}</p>
      </div>
    </article>
  );
}

function App() {
  const [form, setForm] = useState(initialForm);
  const [result, setResult] = useState(null);
  const [activeTab, setActiveTab] = useState("overview");
  const [showPdf, setShowPdf] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [advanced, setAdvanced] = useState(false);

  const selectedSection = useMemo(() => result?.plan?.[activeTab] || {}, [activeTab, result]);

  function updateField(event) {
    const { name, value, type, checked } = event.target;
    setForm((current) => ({ ...current, [name]: type === "checkbox" ? checked : value }));
  }

  async function submit(event) {
    event.preventDefault();
    setLoading(true);
    setError("");
    setResult(null);
    try {
      // Basic validation
      if (new Date(form.start_date) > new Date(form.end_date)) {
        throw new Error("Start date must be on or before end date.");
      }
      if (Number(form.travelers) < 1) {
        throw new Error("At least one traveler is required.");
      }
      if (Number(form.budget) <= 0) {
        throw new Error("Budget must be a positive number.");
      }
      const payload = {
        ...form,
        budget: Number(form.budget),
        travelers: Number(form.travelers),
        places_of_interest: form.places_of_interest
          .split(",")
          .map((item) => item.trim())
          .filter(Boolean),
      };
      const response = await planTrip(payload);
      setResult(response);
      setActiveTab("overview");
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  return (
    <main className="app-shell">
      <Header />
      <section className="workspace">
        <aside className="planner-panel">
          <div className="panel-header">
            <div>
              <p className="eyebrow">LangGraph Supervisor</p>
              <h1>Trip Planner</h1>
            </div>
            <div className="status-pill">{loading ? "Running" : "Ready"}</div>
          </div>

          <form onSubmit={submit} className="trip-form">
            <div className="field-grid two">
              <label>
                Source
                <input name="source" value={form.source} onChange={updateField} required />
              </label>
              <label>
                Destination
                <input name="destination" value={form.destination} onChange={updateField} required />
              </label>
            </div>
            <div className="field-grid two">
              <label>
                Start
                <input type="date" name="start_date" value={form.start_date} onChange={updateField} required />
              </label>
              <label>
                End
                <input type="date" name="end_date" value={form.end_date} onChange={updateField} required />
              </label>
            </div>
            <div className="field-grid three">
              <label>
                Budget
                <input type="number" min="1" name="budget" value={form.budget} onChange={updateField} required />
              </label>
              <label>
                Currency
                <input name="currency" value={form.currency} onChange={updateField} maxLength="3" required />
              </label>
              <label>
                Travelers
                <input type="number" min="1" name="travelers" value={form.travelers} onChange={updateField} required />
              </label>
            </div>
            <div style={{display: 'flex', justifyContent: 'space-between', alignItems: 'center'}}>
              <small>Advanced options</small>
              <button type="button" className="link" onClick={() => setAdvanced((v) => !v)}>{advanced ? 'Hide' : 'Show'}</button>
            </div>
            {advanced && (
              <>
                <div className="field-grid two">
                  <label>
                    Travel type
                    <select name="travel_type" value={form.travel_type} onChange={updateField}>
                      <option value="solo">Solo</option>
                      <option value="family">Family</option>
                      <option value="couple">Couple</option>
                      <option value="business">Business</option>
                      <option value="friends">Friends</option>
                    </select>
                  </label>
                  <label>
                    Style
                    <select name="luxury_preference" value={form.luxury_preference} onChange={updateField}>
                      <option value="budget">Budget</option>
                      <option value="balanced">Balanced</option>
                      <option value="luxury">Luxury</option>
                    </select>
                  </label>
                </div>
                <label>
                  Hotel preferences
                  <textarea name="hotel_preferences" value={form.hotel_preferences} onChange={updateField} />
                </label>
                <label>
                  Food preferences
                  <textarea name="food_preferences" value={form.food_preferences} onChange={updateField} />
                </label>
                <label>
                  Transport preferences
                  <textarea name="transport_preferences" value={form.transport_preferences} onChange={updateField} />
                </label>
                <label>
                  Places of interest
                  <textarea name="places_of_interest" value={form.places_of_interest} onChange={updateField} />
                </label>
              </>
            )}
            <label className="check-row">
              <input type="checkbox" name="return_trip" checked={form.return_trip} onChange={updateField} />
              Return trip
            </label>
            <button className="primary-button" disabled={loading}>
              {loading ? <Loader2 className="spin" size={18} /> : <Plane size={18} />}
              Generate trip
            </button>
            {error && <p className="error-text">{error}</p>}
          </form>
        </aside>

        <section className="results-panel">
          <div className="top-bar">
            <div>
              <p className="eyebrow">Multi-agent output</p>
              <h2>{result?.plan?.title || "Plan workspace"}</h2>
            </div>
            <button
              type="button"
              onClick={() => setShowPdf(true)}
              className={`download-button ${result?.pdf_url ? "" : "disabled"}`}
              disabled={!result?.pdf_url}
              aria-disabled={!result?.pdf_url}
            >
              <Download size={18} />
              PDF
            </button>
          </div>

          <ProgressBar events={result?.events || []} loading={loading} />

          <div className="tabs" role="tablist">
            {tabs.map(([key, label, Icon]) => (
              <button
                key={key}
                className={activeTab === key ? "active" : ""}
                onClick={() => setActiveTab(key)}
                type="button"
              >
                <Icon size={16} />
                {label}
              </button>
            ))}
          </div>

          <section className="result-surface">
            {result ? <SectionView section={selectedSection} name={activeTab} /> : <EmptyState loading={loading} />}

            {showPdf && result?.pdf_url && (
              <div className="pdf-modal" role="dialog" aria-modal="true">
                <div className="pdf-modal-content">
                  <div className="pdf-modal-header">
                    <strong>Preview PDF</strong>
                    <button className="link" onClick={() => setShowPdf(false)}>Close</button>
                  </div>
                  <div className="pdf-frame-container">
                    <iframe 
                      title="PDF Preview" 
                      src={pdfUrl(result.pdf_url)} 
                      style={{width: '100%', height: '70vh', border: '0'}}
                      onLoad={() => console.log('PDF loaded successfully')}
                      onError={() => console.error('PDF failed to load')}
                    />
                    <div className="pdf-fallback">
                      <p>PDF preview not loading? <a href={pdfUrl(result.pdf_url)} target="_blank" rel="noopener noreferrer">Download PDF</a></p>
                    </div>
                  </div>
                </div>
              </div>
            )}
          </section>
        </section>
      </section>
      <footer className="site-footer" style={{marginTop: '18px', textAlign: 'center'}}>
        <small style={{color: '#6b7280'}}>Voyage Atlas</small>
      </footer>
    </main>
  );
}

function ProgressBar({ events, loading }) {
  const agentSteps = [
    "orchestrator",
    "memory_agent", 
    "weather_agent",
    "transport_agent",
    "hotel_agent",
    "places_agent",
    "budget_agent",
    "itinerary_agent",
    "final_review_agent",
    "pdf_generator_agent"
  ];

  // Get unique completed agents to avoid duplicates
  const completedAgents = [
    ...new Set(
      events
        .filter(event => event.status === "completed")
        .map(event => event.agent)
        .filter(agent => agentSteps.includes(agent))
    )
  ];

  const progressPercentage = Math.min((completedAgents.length / agentSteps.length) * 100, 100);

  if (!loading && events.length === 0) {
    return null;
  }

  return (
    <div className="agent-progress">
      <div className="progress-container">
        <div 
          className="progress-bar" 
          style={{ width: `${progressPercentage}%` }}
        />
      </div>
      
      <div className="progress-text">
        {Math.round(progressPercentage)}% processed
      </div>
    </div>
  );
}

function EmptyState({ loading }) {
  return (
    <div className="empty-state">
      {loading ? <Loader2 className="spin" size={32} /> : <Map size={32} />}
      <p>{loading ? "Agents are researching your trip." : "Submit the form to generate a complete trip plan."}</p>
    </div>
  );
}

function SectionView({ section, name }) {
  if (name === 'places' && section?.attractions?.length) {
    return (
      <div>
        <h3 style={{marginTop:0, marginBottom:12}}>Top attractions</h3>
        <div className="place-grid">
          {section.attractions.map((a, i) => (
            <PlaceCard item={a} key={i} />
          ))}
        </div>
      </div>
    );
  }
  if (name === "itinerary" && section.days) {
    return (
      <div className="day-list">
        {section.days.map((day) => {
          // Check if this is narrative format or old format
          const isNarrative = day.narrative && day.attractions;
          
          return (
            <article className="day-row" key={day.day} style={{borderLeft: '4px solid #0B6E6E', padding: '14px', marginBottom: '14px', background: '#f8fafc', borderRadius: '4px'}}>
              <div style={{marginBottom: '10px', display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', flexWrap: 'wrap', gap: '8px'}}>
                <div>
                  <strong style={{fontSize: '16px', color: '#0D2E3B'}}>Day {day.day}</strong>
                  {day.date && <span style={{color: '#64748B', marginLeft: '8px', fontSize: '14px'}}>• {new Date(day.date).toLocaleDateString('en-US', {weekday: 'short', month: 'short', day: 'numeric'})}</span>}
                </div>
              </div>
              
              {day.title && <p style={{color: '#334155', fontSize: '13px', fontStyle: 'italic', marginBottom: '12px', fontWeight: '600'}}>{day.title}</p>}
              
              {isNarrative ? (
                // Narrative format display
                <div style={{display: 'flex', flexDirection: 'column', gap: '12px'}}>
                  <div style={{background: 'white', padding: '12px', borderRadius: '3px', borderLeft: '3px solid #ff5a5f'}}>
                    <div style={{fontSize: '14px', lineHeight: '1.6', color: '#1f2937'}}>
                      {day.narrative}
                    </div>
                  </div>
                  
                  {day.lunch && (
                    <div style={{fontSize: '13px', color: '#555', marginTop: '4px'}}>
                      <span style={{color: '#ffb400', fontWeight: '600'}}>🍽️ Lunch:</span> {day.lunch}
                    </div>
                  )}
                  {day.dinner && (
                    <div style={{fontSize: '13px', color: '#555'}}>
                      <span style={{color: '#ff5a5f', fontWeight: '600'}}>🍴 Dinner:</span> {day.dinner}
                    </div>
                  )}
                  
                  {day.attractions && day.attractions.length > 0 && (
                    <div style={{marginTop: '8px', fontSize: '12px'}}>
                      <strong style={{color: '#0d2e3b', display: 'block', marginBottom: '6px'}}>📍 Attractions:</strong>
                      <ul style={{margin: 0, paddingLeft: '20px', color: '#555'}}>
                        {day.attractions.map((attr, i) => (
                          <li key={i} style={{marginBottom: '4px'}}>{attr}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              ) : (
                // Old format display (fallback)
                <div style={{display: 'grid', gap: '8px'}}>
                  {day.morning && (
                    <div style={{paddingLeft: '8px', borderLeft: '2px solid #D97706', color: '#334155'}}>
                      <strong style={{color: '#D97706', fontSize: '12px'}}>Morning:</strong> {day.morning}
                    </div>
                  )}
                  {day.afternoon && (
                    <div style={{paddingLeft: '8px', borderLeft: '2px solid #0B6E6E', color: '#334155'}}>
                      <strong style={{color: '#0B6E6E', fontSize: '12px'}}>Afternoon:</strong> {day.afternoon}
                    </div>
                  )}
                  {day.evening && (
                    <div style={{paddingLeft: '8px', borderLeft: '2px solid #15803D', color: '#334155'}}>
                      <strong style={{color: '#15803D', fontSize: '12px'}}>Evening:</strong> {day.evening}
                    </div>
                  )}
                </div>
              )}
            </article>
          );
        })}
      </div>
    );
  }
  return <JsonTree value={section} />;
}

function JsonTree({ value }) {
  if (Array.isArray(value)) {
    return (
      <div className="stack">
        {value.map((item, index) => (
          <JsonTree value={item} key={index} />
        ))}
      </div>
    );
  }
  if (value && typeof value === "object") {
    return (
      <div className="kv-grid">
        {Object.entries(value).map(([key, item]) => (
          <div className="kv-row" key={key}>
            <strong>{key.replaceAll("_", " ")}</strong>
            <JsonTree value={item} />
          </div>
        ))}
      </div>
    );
  }
  return <span className="leaf">{String(value ?? "Not available")}</span>;
}

createRoot(document.getElementById("root")).render(<App />);
