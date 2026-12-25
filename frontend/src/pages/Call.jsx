import { useEffect, useState } from 'react'
import { useParams } from 'react-router'
import { getCall, getConsentMessage, saveConsent } from '../api.js'
import { useSpeaker } from '../hooks/useSpeaker.js'
import Home from './Home.jsx'

const TRY_AGAIN = 'कुछ गड़बड़ हो गई। कृपया फिर से कोशिश करें।'

/** Shows the right step for one call: consent, conversation or goodbye. */
export default function Call() {
  const { callId } = useParams()
  const [call, setCall] = useState(null)
  const [problem, setProblem] = useState('')
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let left = false
    getCall(callId)
      .then((found) => !left && setCall(found))
      .catch((error) => {
        if (left) return
        const missing = error.status === 404 || error.status === 422
        setProblem(missing ? 'missing' : 'unreachable')
      })
    return () => {
      left = true
    }
  }, [callId, attempt])

  function reload() {
    setProblem('')
    setCall(null)
    setAttempt(attempt + 1)
  }

  if (problem === 'missing') return <Screen>यह बातचीत नहीं मिली।</Screen>
  if (problem) {
    return (
      <Screen>
        <p>{TRY_AGAIN}</p>
        <BigButton onClick={reload}>फिर से कोशिश करें</BigButton>
      </Screen>
    )
  }
  if (!call) return <Screen>एक क्षण…</Screen>
  if (call.status === 'created') {
    return <ConsentStep call={call} onAnswered={setCall} onOutdated={reload} />
  }
  if (call.status === 'declined') {
    return <Screen>कोई बात नहीं। कुछ भी रिकॉर्ड नहीं किया गया। धन्यवाद।</Screen>
  }
  return <Home />
}

/** The microphone is never used here. */
function ConsentStep({ call, onAnswered, onOutdated }) {
  const [message, setMessage] = useState('')
  const [waiting, setWaiting] = useState(false)
  const [problem, setProblem] = useState('')
  const speaker = useSpeaker()

  async function attempt(work) {
    setProblem('')
    setWaiting(true)
    try {
      await work()
    } catch (error) {
      // 409 means this call was already answered, perhaps on another device.
      if (error.status === 409) onOutdated()
      else setProblem(TRY_AGAIN)
    } finally {
      setWaiting(false)
    }
  }

  // The message is made only after a tap. Browsers need the tap to allow sound,
  // and opening the page then costs nothing.
  function begin() {
    speaker.prepare()
    attempt(async () => {
      const consent = await getConsentMessage(call.id)
      setMessage(consent.message)
      speaker.load(consent.audio)
    })
  }

  function answer(agreed) {
    speaker.stop()
    attempt(async () => onAnswered(await saveConsent(call.id, agreed)))
  }

  return (
    <Screen>
      {message ? (
        <>
          <p className="text-left text-3xl leading-relaxed">{message}</p>
          <div className="flex flex-wrap justify-center gap-6">
            <BigButton onClick={() => answer(true)} disabled={waiting}>
              हाँ
            </BigButton>
            <BigButton onClick={() => answer(false)} disabled={waiting} color="bg-red-800">
              नहीं
            </BigButton>
          </div>
          {speaker.loaded && (
            <button
              type="button"
              onClick={speaker.play}
              disabled={speaker.speaking || waiting}
              className="cursor-pointer rounded-full border-2 border-stone-900 px-8 py-4 text-2xl disabled:invisible"
            >
              फिर से सुनें
            </button>
          )}
        </>
      ) : (
        <>
          <p>नमस्ते {call.address_as}</p>
          <BigButton onClick={begin} disabled={waiting}>
            {waiting ? 'एक क्षण…' : 'शुरू करें'}
          </BigButton>
        </>
      )}
      <p role="alert" className="text-2xl text-red-800">
        {problem}
      </p>
    </Screen>
  )
}

function Screen({ children }) {
  return (
    <main
      lang="hi"
      className="flex min-h-screen flex-col items-center justify-center gap-10 bg-amber-50 p-6 text-center text-3xl font-semibold text-stone-900"
    >
      <h1 className="text-4xl font-bold">कथन</h1>
      <div className="flex max-w-2xl flex-col items-center gap-10">{children}</div>
    </main>
  )
}

function BigButton({ onClick, disabled = false, color = 'bg-green-800', children }) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      className={`${color} min-w-44 cursor-pointer touch-manipulation rounded-full px-10 py-7 text-4xl font-bold text-white shadow-lg disabled:cursor-default disabled:bg-stone-600`}
    >
      {children}
    </button>
  )
}
