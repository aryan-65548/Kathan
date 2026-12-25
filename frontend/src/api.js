const TIMEOUT_MS = 30_000
// For steps where Kathan listens, thinks or speaks. Long enough for a
// three-minute answer, but never waits forever.
const KATHAN_TIMEOUT_MS = 90_000

/**
 * Throws an Error if the request fails. error.status is set if the backend answered.
 * Without a session it also opens the login page, unless stay is true.
 */
async function request(path, { timeout = TIMEOUT_MS, stay = false, ...options } = {}) {
  const response = await fetch(`/api${path}`, { ...options, signal: AbortSignal.timeout(timeout) })
  if (response.status === 401 && !stay) {
    const next = encodeURIComponent(location.pathname + location.search)
    location.replace(`/login?next=${next}`)
  }
  if (!response.ok) {
    const error = new Error(`Request to ${path} failed: ${response.status}`)
    error.status = response.status
    throw error
  }
  // 204 means it worked and there is nothing to read.
  return response.status === 204 ? null : response.json()
}

function postJson(path, body, options) {
  return request(path, {
    ...options,
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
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
  return request(`/calls/${callId}/consent`, { timeout: KATHAN_TIMEOUT_MS })
}

/** After Yes, the returned call has Kathan's first question. */
export function saveConsent(callId, agreed) {
  return postJson(`/calls/${callId}/consent`, { agreed }, { timeout: KATHAN_TIMEOUT_MS })
}

/**
 * Sends a Blob from useRecorder as it is, and returns the call with Kathan's reply.
 * position is the number of turns before this answer, so sending it again is safe.
 */
export function sendTurn(callId, position, recording) {
  return request(`/calls/${callId}/turns?position=${position}`, {
    method: 'POST',
    headers: { 'Content-Type': recording.type || 'application/octet-stream' },
    body: recording,
    // Leaving the page would lose the recording.
    stay: true,
    timeout: KATHAN_TIMEOUT_MS,
  })
}

export function endCall(callId) {
  return postJson(`/calls/${callId}/end`)
}

/** Every story, newest first, including those still being prepared. */
export function getStories() {
  return request('/stories')
}

export function getStory(storyId) {
  return request(`/stories/${storyId}`)
}

/** Saves a family question. The returned question has the call_id that it will open. */
export function askQuestion(storyId, askedBy, text) {
  return postJson(
    `/stories/${storyId}/questions`,
    { asked_by: askedBy, text },
    { timeout: KATHAN_TIMEOUT_MS },
  )
}

/** Deletes the story, the words and the recordings. This cannot be undone. */
export function deleteStory(storyId) {
  // An answer may still be finishing, and deleting waits for it.
  return request(`/stories/${storyId}`, { method: 'DELETE', timeout: KATHAN_TIMEOUT_MS })
}

/** The address of one turn's recording. */
export function audioUrl(turnId) {
  return `/api/audio/${turnId}`
}
