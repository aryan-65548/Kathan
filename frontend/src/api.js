export async function getHealth() {
  const response = await fetch('/api/health')
  if (!response.ok) throw new Error(`Health check failed: ${response.status}`)
  return response.json()
}

// Long enough for a three-minute answer, but never waits forever.
const TURN_TIMEOUT_MS = 60_000

// The recording is a Blob from useRecorder. It is sent as it is.
export async function sendTurn(recording) {
  const response = await fetch('/api/turns', {
    method: 'POST',
    headers: { 'Content-Type': recording.type || 'application/octet-stream' },
    body: recording,
    signal: AbortSignal.timeout(TURN_TIMEOUT_MS),
  })
  if (!response.ok) throw new Error(`Sending the recording failed: ${response.status}`)
  return response.json()
}
