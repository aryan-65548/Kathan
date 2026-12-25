import { useEffect, useRef, useState } from 'react'

const SILENCE =
  'data:audio/wav;base64,UklGRjQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YRAAAACAgICAgICAgICAgICAgICA'

/**
 * Plays Kathan's speech through one audio player.
 *
 * Use one speaker for a whole call. Safari allows sound per player, so a new
 * player would need a new tap.
 */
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
      forget(urlRef)
    }
  }, [])

  // Browsers may block sound that does not follow a tap. Offer a button that
  // calls play() as well.
  function play() {
    const audio = audioRef.current
    if (!audio || !urlRef.current) return
    audio.src = urlRef.current
    audio.play().catch(() => setSpeaking(false))
  }

  // Call this on a tap. It stops the current speech, so Kathan does not record
  // itself, and lets the browser play the next one without a tap.
  function prepare() {
    const audio = audioRef.current
    audio.pause()
    audio.src = SILENCE
    audio.play().catch(() => {})
  }

  // Start playing this address. null means there is nothing to play.
  function load(url) {
    if (!audioRef.current) return
    audioRef.current.pause()
    forget(urlRef)
    urlRef.current = url && new URL(url, window.location.href).href
    setLoaded(Boolean(url))
    play()
  }

  // A short sound while Kathan thinks. It does not replace the loaded speech.
  function playClip(url) {
    const audio = audioRef.current
    if (!audio) return
    audio.src = url
    audio.play().catch(() => {})
  }

  function stop() {
    audioRef.current?.pause()
  }

  return { speaking, loaded, play, prepare, load, playClip, stop }
}

/** Turn base64 WAV audio into an address for load(). null stays null. */
export function toAudioUrl(base64) {
  if (!base64) return null
  const bytes = Uint8Array.from(atob(base64), (character) => character.charCodeAt(0))
  return URL.createObjectURL(new Blob([bytes], { type: 'audio/wav' }))
}

function forget(urlRef) {
  if (urlRef.current?.startsWith('blob:')) URL.revokeObjectURL(urlRef.current)
  urlRef.current = null
}
