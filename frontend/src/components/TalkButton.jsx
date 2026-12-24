const LOOKS = {
  idle: { label: 'Talk', hint: 'Tap to start speaking', color: 'bg-green-800' },
  starting: { label: 'Wait', hint: 'Turning on the microphone…', color: 'bg-stone-600' },
  recording: { label: 'Done', hint: 'Tap when you have finished', color: 'bg-red-800' },
}

/** The one main action on the screen. status comes from useRecorder. */
export default function TalkButton({ status, secondsLeft, onStart, onFinish, disabled = false }) {
  const { label, hint, color } = LOOKS[status]
  const recording = status === 'recording'
  const blocked = disabled || status === 'starting'

  return (
    <div className="flex flex-col items-center gap-6">
      <button
        type="button"
        onClick={recording ? onFinish : onStart}
        disabled={blocked}
        className={`${color} size-56 cursor-pointer touch-manipulation rounded-full text-5xl font-bold text-white shadow-lg select-none focus-visible:outline-4 focus-visible:outline-offset-4 focus-visible:outline-stone-900 disabled:cursor-default disabled:bg-stone-600`}
      >
        {label}
      </button>
      <p className={`text-2xl text-stone-900 ${disabled ? 'invisible' : ''}`}>{hint}</p>
      {/* Always takes up space, so the button does not move while recording. */}
      <p className={`text-2xl font-semibold text-stone-900 ${recording ? '' : 'invisible'}`}>
        Time left: {formatTime(secondsLeft)}
      </p>
    </div>
  )
}

function formatTime(seconds) {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
}
