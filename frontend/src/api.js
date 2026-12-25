const TIMEOUT_MS = 30_000
// Long enough for a three-minute answer, but never waits forever.
const TURN_TIMEOUT_MS = 60_000

/** Throws an Error if the request fails. error.status is set if the backend answered. */
async function request(path, { timeout = TIMEOUT_MS, ...options } = {}) {
  const response = await fetch(`/api${path}`, { ...options, signal: AbortSignal.timeout(timeout) })
  if (!response.ok) {
    const error = new Error(`Request to ${path} failed: ${response.status}`)
    error.status = response.status
    throw error
  }
  return response.json()
}

function postJson(path, body) {
  return request(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export function getHealth() {
  return request('/health')
}

/** details: elder_name, address_as, family_name, recipients and topics (a list). */
export function createCall(details) {
  return postJson('/calls', details)
}

export function getCall(callId) {
  return request(`/calls/${callId}`)
}

/** Returns the message and its audio as base64, or null audio if it could not be spoken. */
export function getConsentMessage(callId) {
  return request(`/calls/${callId}/consent`)
}

export function saveConsent(callId, agreed) {
  return postJson(`/calls/${callId}/consent`, { agreed })
}

/** The recording is a Blob from useRecorder. It is sent as it is. */
export function sendTurn(recording) {
  return request('/turns', {
    method: 'POST',
    headers: { 'Content-Type': recording.type || 'application/octet-stream' },
    body: recording,
    timeout: TURN_TIMEOUT_MS,
  })
}
