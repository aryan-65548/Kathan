import { useCallback, useEffect, useRef, useState } from 'react'

// Chrome, Firefox and Safari do not all support the same formats.
const FORMATS = ['audio/webm;codecs=opus', 'audio/mp4', 'audio/ogg;codecs=opus']

/**
 * Records one answer from the microphone.
 *
 * The microphone turns on only when start() is called, and turns off fully
 * after finish(), cancel(), the time limit, or leaving the page.
 *
 * status: 'idle', 'starting' (waiting for permission) or 'recording'
 * error: null, 'unsupported', 'permission', 'no-microphone' or 'failed'
 * onRecording: receives the finished recording as a Blob
 */
export function useRecorder({ onRecording, maxSeconds = 180 }) {
  const [status, setStatus] = useState('idle')
  const [error, setError] = useState(null)
  const [secondsLeft, setSecondsLeft] = useState(maxSeconds)
  const sessionRef = useRef(null)
  const onRecordingRef = useRef(onRecording)

  useEffect(() => {
    onRecordingRef.current = onRecording
  }, [onRecording])

  // Stop at once and throw the recording away.
  const cancel = useCallback(() => {
    const session = sessionRef.current
    if (!session) return
    sessionRef.current = null
    if (session.recorder?.state === 'recording') session.recorder.stop()
    release(session)
    setStatus('idle')
  }, [])

  // Stop and hand over the recording.
  const finish = useCallback(() => {
    const session = sessionRef.current
    if (session?.recorder) {
      if (session.recorder.state === 'recording') session.recorder.stop()
    } else {
      // Permission is still pending, so there is nothing to keep.
      cancel()
    }
  }, [cancel])

  const start = useCallback(async () => {
    if (sessionRef.current) return
    const session = { stream: null, recorder: null, timer: null }
    sessionRef.current = session
    setError(null)
    setSecondsLeft(maxSeconds)
    setStatus('starting')

    const fail = (reason) => {
      release(session)
      if (sessionRef.current !== session) return
      sessionRef.current = null
      setError(reason)
      setStatus('idle')
    }

    // Browsers hide the microphone on pages without HTTPS, except localhost.
    if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
      fail('unsupported')
      return
    }

    try {
      session.stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      if (sessionRef.current !== session) {
        // Cancelled while the browser was asking for permission.
        release(session)
        return
      }

      const chunks = []
      const mimeType = FORMATS.find((format) => MediaRecorder.isTypeSupported(format))
      const recorder = new MediaRecorder(session.stream, mimeType ? { mimeType } : {})
      recorder.ondataavailable = (event) => {
        if (event.data.size > 0) chunks.push(event.data)
      }
      // This also runs if the microphone is unplugged, so that part is kept.
      recorder.onstop = () => {
        if (sessionRef.current !== session) return
        if (chunks.length === 0) {
          fail('failed')
          return
        }
        release(session)
        sessionRef.current = null
        setStatus('idle')
        onRecordingRef.current(new Blob(chunks, { type: recorder.mimeType || chunks[0].type }))
      }
      recorder.start()
      session.recorder = recorder

      const endsAt = performance.now() + maxSeconds * 1000
      session.timer = setInterval(() => {
        const left = Math.max(0, Math.ceil((endsAt - performance.now()) / 1000))
        setSecondsLeft(left)
        if (left === 0) finish()
      }, 250)
      setStatus('recording')
    } catch (problem) {
      fail(reasonFor(problem))
    }
  }, [finish, maxSeconds])

  // Turn the microphone off when the page is left.
  useEffect(() => cancel, [cancel])

  return { status, error, secondsLeft, start, finish, cancel }
}

function release(session) {
  clearInterval(session.timer)
  session.stream?.getTracks().forEach((track) => track.stop())
}

function reasonFor(problem) {
  if (problem?.name === 'NotAllowedError') return 'permission'
  if (problem?.name === 'NotFoundError') return 'no-microphone'
  return 'failed'
}
