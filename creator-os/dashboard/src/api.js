// Thin API client. The owner token is kept in this browser's localStorage only;
// it is never compiled into the bundle.
const KEY = 'creatorOsToken'
export const getToken = () => localStorage.getItem(KEY) || ''
export const setToken = (t) => localStorage.setItem(KEY, t)

async function call(method, path, body) {
  const res = await fetch(path, {
    method,
    headers: { 'Content-Type': 'application/json', ...(getToken() ? { Authorization: `Bearer ${getToken()}` } : {}) },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) {
    const err = new Error(data.detail || `${res.status} ${res.statusText}`)
    err.status = res.status
    throw err
  }
  return data
}

export const api = {
  get: (p) => call('GET', p),
  post: (p, b = {}) => call('POST', p, b),
  put: (p, b) => call('PUT', p, b),
}

// Media URLs are loaded by <video>/<img>, which can't send headers.
export const media = (url) => (url ? `${url}${url.includes('?') ? '&' : '?'}token=${encodeURIComponent(getToken())}` : null)
