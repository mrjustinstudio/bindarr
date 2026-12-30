const BASE = '/api';

// Read once at module load. The backend rewrites the meta tag on every
// served index.html, so the value is current per page-load. If auth
// is disabled (key empty) we send no header and Bindarr's middleware
// short-circuits the same way.
function readApiKey() {
  if (typeof document === 'undefined') return '';
  const meta = document.querySelector('meta[name="bindarr-api-key"]');
  return meta?.getAttribute('content') || '';
}

let API_KEY = readApiKey();

// Tests can re-prime this if they swap document state between cases.
export function _refreshApiKey() {
  API_KEY = readApiKey();
}

// X-Requested-With marks a change as Bindarr's own page: the server refuses
// a signed-in change that a browser says came from another site without it.
function authHeaders() {
  const h = { 'X-Requested-With': 'bindarr' };
  if (API_KEY) h['X-Api-Key'] = API_KEY;
  return h;
}

async function check(r) {
  if (r.ok) return r.json();
  // Surface FastAPI {"detail": "..."} bodies instead of generic "400 Bad Request".
  let detail = '';
  try {
    const body = await r.json();
    if (body && typeof body.detail === 'string') detail = body.detail;
  } catch {}
  throw new Error(detail || `${r.status} ${r.statusText}`);
}

export async function getJSON(path) {
  return check(await fetch(`${BASE}${path}`, { headers: authHeaders() }));
}

// Fetch a file with the auth header and hand it to the browser as a
// download. A plain <a href> can't carry the X-Api-Key header.
export async function downloadFile(path, filename) {
  const r = await fetch(`${BASE}${path}`, { headers: authHeaders() });
  if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
  const url = URL.createObjectURL(await r.blob());
  try {
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
  } finally {
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
}

// multipart/form-data POST (file uploads). The browser sets the
// Content-Type with its boundary, so we must not.
export async function postForm(path, formData) {
  return check(
    await fetch(`${BASE}${path}`, { method: 'POST', headers: authHeaders(), body: formData }),
  );
}

export async function postJSON(path, body) {
  return check(
    await fetch(`${BASE}${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...authHeaders() },
      body: JSON.stringify(body),
    }),
  );
}

export async function patchJSON(path, body) {
  return check(
    await fetch(`${BASE}${path}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json', ...authHeaders() },
      body: JSON.stringify(body),
    }),
  );
}

export async function putJSON(path, body) {
  return check(
    await fetch(`${BASE}${path}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json', ...authHeaders() },
      body: JSON.stringify(body),
    }),
  );
}

export async function del(path) {
  const r = await fetch(`${BASE}${path}`, {
    method: 'DELETE',
    headers: authHeaders(),
  });
  if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
  // DELETE returning JSON is idiomatic for our routes that return state.
  // Tolerate both empty (204) and JSON bodies — caller picks what to do.
  const text = await r.text();
  return text ? JSON.parse(text) : null;
}
