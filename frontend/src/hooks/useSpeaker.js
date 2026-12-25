import { useEffect, useRef, useState } from 'react'

const SILENCE =
  'data:audio/wav;base64,UklGRjQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YRAAAACAgICAgICAgICAgICAgICA'

/** Plays Kathan's speech through one audio player. */
export function useSpeaker() {
  const [speaking, setSpeaking] = useState(false)
  const [loaded, setLoaded] = useState(false)
  const audioRef = useRef(null)
  const urlRef = useRef(null)

  useEffect(() => {
    const audio = new Audio()
    audioRef.current = audio
    // The silent sound also plays here, so only real speech counts.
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

  // Browsers may block sound that does not follow a tap. Offer a
  // button that calls play() as well.
  function play() {
    const audio = audioRef.current
    if (!audio || !urlRef.current) return
    audio.src = urlRef.current
    audio.play().catch(() => setSpeaking(false))
  }

  // Call this on a tap. It stops the current speech, so Kathan does not
  // record itself, and lets the browser play the next one without a tap.
  function prepare() {
    const audio = audioRef.current
    audio.pause()
    audio.src = SILENCE
    audio.play().catch(() => {})
  }

  // base64 is null when there is nothing to play.
  function load(base64) {
    if (!audioRef.current) return
    if (urlRef.current) URL.revokeObjectURL(urlRef.current)
    urlRef.current = base64 ? URL.createObjectURL(toWav(base64)) : null
    setLoaded(Boolean(base64))
    play()
  }

  function stop() {
    audioRef.current?.pause()
  }

  return { speaking, loaded, play, prepare, load, stop }
}

function toWav(base64) {
  const bytes = Uint8Array.from(atob(base64), (character) => character.charCodeAt(0))
  return new Blob([bytes], { type: 'audio/wav' })
}
