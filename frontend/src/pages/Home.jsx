import { useEffect, useState } from 'react'
import { getHealth, sendTurn } from '../api.js'
import TalkButton from '../components/TalkButton.jsx'
import { useRecorder } from '../hooks/useRecorder.js'

const MICROPHONE_PROBLEMS = {
  permission: 'Kathan needs the microphone. Please allow it in your browser, then tap Talk.',
  'no-microphone': 'No microphone was found. Please connect one, then tap Talk.',
  unsupported: 'This browser cannot record here. Please try Chrome or Safari.',
  failed: 'The microphone did not work. Please tap Talk to try again.',
}

export default function Home() {
  const [backendDown, setBackendDown] = useState(false)
  const [sending, setSending] = useState(false)
  const [message, setMessage] = useState('')
  // Kept until it is sent, so a lost connection does not lose the answer.
  const [unsent, setUnsent] = useState(null)

  useEffect(() => {
    getHealth().catch(() => setBackendDown(true))
  }, [])

  async function send(recording) {
    setUnsent(recording)
    setSending(true)
    setMessage('Sending…')
    try {
      await sendTurn(recording)
      setUnsent(null)
      setBackendDown(false)
      setMessage('Your answer is saved.')
    } catch {
      setMessage('Your answer was not sent. You can send it again.')
    } finally {
      setSending(false)
    }
  }

  const recorder = useRecorder({ onRecording: send })

  function startRecording() {
    setMessage('')
    recorder.start()
  }

  const problem = MICROPHONE_PROBLEMS[recorder.error]

  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-8 bg-amber-50 p-6 text-center text-stone-900">
      <h1 className="text-5xl font-bold">Kathan</h1>

      <TalkButton
        status={recorder.status}
        secondsLeft={recorder.secondsLeft}
        onStart={startRecording}
        onFinish={recorder.finish}
        disabled={sending}
      />

      <p role="status" className="min-h-16 max-w-md text-2xl font-semibold">
        {problem ?? message}
      </p>

      {unsent && !sending && recorder.status === 'idle' && (
        <button
          type="button"
          onClick={() => send(unsent)}
          className="cursor-pointer rounded-full border-2 border-stone-900 px-8 py-4 text-2xl font-semibold"
        >
          Send again
        </button>
      )}

      {backendDown && (
        <p className="text-xl font-semibold text-red-800">Kathan is not reachable right now.</p>
      )}
    </main>
  )
}
