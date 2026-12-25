import { useEffect, useRef, useState } from 'react'
import { Link, useParams } from 'react-router'
import { audioUrl, getCall, getConsentMessage, saveConsent } from '../api.js'
import Conversation from '../components/Conversation.jsx'
import { BigButton, Screen, SmallButton } from '../components/Screen.jsx'
import { toAudioUrl, useSpeaker } from '../hooks/useSpeaker.js'

const TRY_AGAIN = 'कुछ गड़बड़ हो गई। कृपया फिर से कोशिश करें।'

/** Shows the right step for one call: consent, conversation or goodbye. */
export default function Call() {
  const { callId } = useParams()
  const [call, setCall] = useState(null)
  const [problem, setProblem] = useState('')
  const [attempt, setAttempt] = useState(0)
  const speaker = useSpeaker()
  const lastSpokenRef = useRef(null)

  // Show the new state of the call, and say Kathan's words if they are new.
  function update(next) {
    setCall(next)
    const last = next.turns.at(-1)
    if (last?.speaker !== 'kathan' || last.id === lastSpokenRef.current) return
    lastSpokenRef.current = last.id
    speaker.load(last.has_audio ? audioUrl(last.id) : null)
  }

  useEffect(() => {
    let left = false
    getCall(callId)
      .then((found) => {
        if (left) return
        // Do not repeat the last words of a call that is already over.
        if (found.status === 'active') update(found)
        else setCall(found)
      })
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
    return <ConsentStep call={call} speaker={speaker} onAnswered={update} onOutdated={reload} />
  }
  if (call.status === 'declined') {
    return <Screen>कोई बात नहीं। कुछ भी रिकॉर्ड नहीं किया गया। धन्यवाद।</Screen>
  }
  if (call.status === 'active') {
    return <Conversation call={call} speaker={speaker} onChange={update} />
  }
  return (
    <Screen>
      <p>बातचीत पूरी हुई। आपका बहुत-बहुत धन्यवाद।</p>
      {call.story_id && (
        <Link to={`/story/${call.story_id}`} className="text-2xl underline">
          कहानी देखें
        </Link>
      )}
    </Screen>
  )
}

/** The microphone is never used here. */
function ConsentStep({ call, speaker, onAnswered, onOutdated }) {
  const [message, setMessage] = useState('')
  const [waiting, setWaiting] = useState(false)
  const [problem, setProblem] = useState('')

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
      speaker.load(toAudioUrl(consent.audio))
    })
  }

  function answer(agreed) {
    // Yes is a tap, so Kathan may then speak the first question.
    speaker.prepare()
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
            <SmallButton onClick={speaker.play} disabled={speaker.speaking || waiting}>
              फिर से सुनें
            </SmallButton>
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
