import { useEffect, useRef, useState } from 'react'
import { getHealth, sendTurn } from '../api.js'
import TalkButton from '../components/TalkButton.jsx'
import { useRecorder } from '../hooks/useRecorder.js'

const MICROPHONE_PROBLEMS = {
  permission: 'Kathan needs the microphone. Please allow it in your browser, then tap Talk.',
  'no-microphone': 'No microphone was found. Please connect one, then tap Talk.',
  unsupported: 'This browser cannot record here. Please try Chrome or Safari.',
  failed: 'The microphone did not work. Please tap Talk to try again.',
}

const STATES = {
  ready: 'Ready when you are',
  listening: 'Listening…',
  thinking: 'Thinking…',
  speaking: 'Kathan is speaking…',
}

const SILENCE =
  'data:audio/wav;base64,UklGRjQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YRAAAACAgICAgICAgICAgICAgICA'

export default function Home() {
  const [backendDown, setBackendDown] = useState(false)
  const [thinking, setThinking] = useState(false)
  const [question, setQuestion] = useState('')
  const [notice, setNotice] = useState('')
  // Kept until it is sent, so a lost connection does not lose the answer.
  const [unsent, setUnsent] = useState(null)
  const speaker = useSpeaker()

  useEffect(() => {
    getHealth().catch(() => setBackendDown(true))
  }, [])

  async function send(recording) {
    setUnsent(recording)
    setNotice('')
    setThinking(true)
    try {
      const turn = await sendTurn(recording)
      setUnsent(null)
      setBackendDown(false)
      setQuestion(turn.question)
      speaker.load(turn.question_audio)
    } catch {
      setNotice('Something went wrong. Your answer is still here, so you can send it again.')
    } finally {
      setThinking(false)
    }
  }

  const recorder = useRecorder({ onRecording: send })

  function startRecording() {
    setNotice('')
    speaker.prepare()
    recorder.start()
  }

  const idle = recorder.status === 'idle' && !thinking
  let state = 'ready'
  if (recorder.status === 'recording') state = 'listening'
  else if (thinking) state = 'thinking'
  else if (speaker.speaking) state = 'speaking'

  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-8 bg-amber-50 p-6 text-center text-stone-900">
      <h1 className="text-4xl font-bold">Kathan</h1>

      {question && (
        <p lang="hi" className="max-w-2xl text-3xl leading-relaxed font-semibold">
          {question}
        </p>
      )}

      <p role="status" className="text-2xl">
        {STATES[state]}
      </p>

      <TalkButton
        status={recorder.status}
        secondsLeft={recorder.secondsLeft}
        onStart={startRecording}
        onFinish={recorder.finish}
        disabled={thinking}
      />

      <p role="alert" className="max-w-md text-2xl font-semibold text-red-800">
        {MICROPHONE_PROBLEMS[recorder.error] ?? notice}
      </p>

      {idle && unsent && <SmallButton onClick={() => send(unsent)}>Send again</SmallButton>}

      {idle && !unsent && speaker.loaded && !speaker.speaking && (
        <SmallButton onClick={speaker.play}>Hear the question</SmallButton>
      )}

      {backendDown && (
        <p className="text-xl font-semibold text-red-800">Kathan is not reachable right now.</p>
      )}
    </main>
  )
}

function SmallButton({ onClick, children }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="cursor-pointer rounded-full border-2 border-stone-900 px-8 py-4 text-2xl font-semibold"
    >
      {children}
    </button>
  )
}

/** Plays Kathan's spoken questions through one audio player. */
function useSpeaker() {
  const [speaking, setSpeaking] = useState(false)
  const [loaded, setLoaded] = useState(false)
  const audioRef = useRef(null)
  const urlRef = useRef(null)

  useEffect(() => {
    const audio = new Audio()
    audioRef.current = audio
    // The silent sound also plays here, so only real questions count.
    audio.onplaying = () => setSpeaking(audio.src === urlRef.current)
    audio.onpause = () => setSpeaking(false)
    audio.onended = () => setSpeaking(false)
    return () => {
      audioRef.current = null
      audio.pause()
      if (urlRef.current) URL.revokeObjectURL(urlRef.current)
      urlRef.current = null
    }
  }, [])

  // Browsers may block sound that does not follow a tap. If that happens, the
  // "Hear the question" button is still there.
  function play() {
    const audio = audioRef.current
    if (!audio || !urlRef.current) return
    audio.src = urlRef.current
    audio.play().catch(() => setSpeaking(false))
  }

  // Call this on a tap. It stops the current question, so Kathan does not
  // record itself, and lets the browser play the next one without a tap.
  function prepare() {
    const audio = audioRef.current
    audio.pause()
    audio.src = SILENCE
    audio.play().catch(() => {})
  }

  // base64 is null when the question could not be spoken.
  function load(base64) {
    if (!audioRef.current) return
    if (urlRef.current) URL.revokeObjectURL(urlRef.current)
    urlRef.current = base64 ? URL.createObjectURL(toWav(base64)) : null
    setLoaded(Boolean(base64))
    play()
  }

  return { speaking, loaded, play, prepare, load }
}

function toWav(base64) {
  const bytes = Uint8Array.from(atob(base64), (character) => character.charCodeAt(0))
  return new Blob([bytes], { type: 'audio/wav' })
}
