import { useEffect, useRef, useState } from 'react'
import { endCall, getCall, sendTurn } from '../api.js'
import { useRecorder } from '../hooks/useRecorder.js'
import { BigButton, Screen, SmallButton } from './Screen.jsx'
import TalkButton from './TalkButton.jsx'

const MICROPHONE_PROBLEMS = {
  permission: 'कथन को माइक चाहिए। कृपया ब्राउज़र में माइक की अनुमति दें, फिर बोलिए दबाएँ।',
  'no-microphone': 'माइक नहीं मिला। कृपया माइक जोड़ें, फिर बोलिए दबाएँ।',
  unsupported: 'इस ब्राउज़र में रिकॉर्डिंग नहीं हो सकती। कृपया Chrome या Safari में खोलें।',
  failed: 'माइक ने काम नहीं किया। कृपया फिर से बोलिए दबाएँ।',
}
const NOT_SENT = 'आपकी बात भेजी नहीं जा सकी। वह यहीं सुरक्षित है, कृपया फिर से भेजें।'
const NOT_CLEAR = 'रिकॉर्डिंग ठीक से नहीं हुई। कृपया फिर से बोलिए।'

// Kathan's voice saying "हम्म, जी।", so a long pause does not feel like silence.
// Made once with speak(). Make it again if TTS_SPEAKER changes.
const HMM_CLIP = '/hmm.wav'
const HMM_AFTER_MS = 2000

const STATES = {
  ready: 'अब आपकी बारी है',
  listening: 'मैं सुन रही हूँ…',
  thinking: 'एक क्षण…',
  speaking: 'कथन बोल रही है…',
}

/** An active call: Kathan asks, the elder answers, until Stop or the time limit. */
export default function Conversation({ call, speaker, onChange }) {
  const [thinking, setThinking] = useState(false)
  const [notice, setNotice] = useState('')
  // { recording, position }, kept until sent, so a lost connection loses nothing.
  const [unsent, setUnsent] = useState(null)
  const [stopped, setStopped] = useState(false)
  const stoppedRef = useRef(false)

  async function send(answer) {
    setUnsent(answer)
    setNotice('')
    setThinking(true)
    try {
      const next = await sendTurn(call.id, answer.position, answer.recording)
      setUnsent(null)
      // After Stop, Kathan says nothing more.
      if (!stoppedRef.current) onChange(next)
    } catch (error) {
      if (stoppedRef.current) return
      if (error.status === 422 || error.status === 413) {
        // Sending the same recording again would not help.
        setUnsent(null)
        setNotice(NOT_CLEAR)
        return
      }
      setNotice(NOT_SENT)
      if (error.status === 409) await catchUp(answer)
    } finally {
      setThinking(false)
    }
  }

  // The call moved on somewhere else, such as in another tab.
  async function catchUp(answer) {
    try {
      const latest = await getCall(call.id)
      if (stoppedRef.current) return
      setUnsent({ ...answer, position: latest.turns.length })
      onChange(latest)
    } catch {
      // The answer is still here, so it can be sent again.
    }
  }

  const speakerRef = useRef(speaker)
  useEffect(() => {
    speakerRef.current = speaker
  })

  useEffect(() => {
    if (!thinking || stopped) return undefined
    const timer = setTimeout(() => speakerRef.current.playClip(HMM_CLIP), HMM_AFTER_MS)
    return () => clearTimeout(timer)
  }, [thinking, stopped])

  const recorder = useRecorder({
    onRecording: (recording) => send({ recording, position: call.turns.length }),
  })

  function startRecording() {
    setNotice('')
    setUnsent(null)
    speaker.prepare()
    recorder.start()
  }

  // Everything goes quiet first. Telling the backend comes after that.
  async function stop() {
    stoppedRef.current = true
    recorder.cancel()
    speaker.stop()
    setStopped(true)
    setNotice('')
    try {
      onChange(await endCall(call.id))
    } catch {
      setNotice('बातचीत रुक गई है, पर यह सहेजा नहीं जा सका। कृपया फिर से कोशिश करें।')
    }
  }

  if (stopped) {
    return (
      <Screen>
        <p>बातचीत रोक दी गई है।</p>
        {notice && (
          <>
            <p role="alert" className="text-2xl text-red-800">
              {notice}
            </p>
            <BigButton onClick={stop}>फिर से कोशिश करें</BigButton>
          </>
        )}
      </Screen>
    )
  }

  const idle = recorder.status === 'idle' && !thinking
  let state = 'ready'
  if (recorder.status === 'recording') state = 'listening'
  else if (thinking) state = 'thinking'
  else if (speaker.speaking) state = 'speaking'

  const question = call.turns.findLast((turn) => turn.speaker === 'kathan')

  return (
    <Screen>
      {question && <p className="leading-relaxed">{question.text}</p>}

      <p role="status" className="text-2xl">
        {STATES[state]}
      </p>

      {idle && unsent ? (
        <>
          <BigButton onClick={() => send(unsent)}>फिर से भेजें</BigButton>
          <SmallButton onClick={startRecording}>नया जवाब दें</SmallButton>
        </>
      ) : (
        <TalkButton
          status={recorder.status}
          secondsLeft={recorder.secondsLeft}
          onStart={startRecording}
          onFinish={recorder.finish}
          disabled={thinking}
        />
      )}

      <p role="alert" className="text-2xl text-red-800">
        {MICROPHONE_PROBLEMS[recorder.error] ?? notice}
      </p>

      {speaker.loaded && (
        <SmallButton onClick={speaker.play} disabled={!idle || speaker.speaking}>
          सवाल फिर से सुनें
        </SmallButton>
      )}

      <SmallButton onClick={stop} color="border-red-800 text-red-800">
        बातचीत बंद करें
      </SmallButton>
    </Screen>
  )
}
