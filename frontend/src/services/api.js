const API_BASE = import.meta.env.VITE_API_BASE;

export async function planTrip(payload) {
  const response = await fetch(`${API_BASE}/trips/plan`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    const detail = await response.json().catch(() => ({}));
    throw new Error(detail.detail || "Trip planning failed");
  }
  return response.json();
}

export function pdfUrl(path) {
  if (!path) return null;
  if (path.startsWith("http")) return path;
  return `${API_BASE.replace(/\/api$/, "")}${path}`;
}

