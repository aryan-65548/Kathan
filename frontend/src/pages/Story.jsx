import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { audioUrl, deleteStory, endCall, getStory } from '../api.js'
import AskBack from '../components/AskBack.jsx'
import FamilyPage, { formatDate, STATUS_TEXT } from '../components/FamilyPage.jsx'

const CHECK_EVERY_MS = 3000

export default function Story() {
  const { storyId } = useParams()
  const [story, setStory] = useState(null)
  const [problem, setProblem] = useState('')
  const [check, setCheck] = useState(0)

  useEffect(() => {
    let left = false
    let timer
    getStory(storyId)
      .then((found) => {
        if (left) return
        setStory(found)
        setProblem('')
        // Look again until the story is ready.
        if (found.status === 'processing') {
          timer = setTimeout(() => setCheck((count) => count + 1), CHECK_EVERY_MS)
        }
      })
      .catch((error) => {
        if (left) return
        const missing = error.status === 404 || error.status === 422
        setProblem(missing ? 'missing' : 'unreachable')
      })
    return () => {
      left = true
      clearTimeout(timer)
    }
  }, [storyId, check])

  const reload = () => setCheck((count) => count + 1)

  return (
    <FamilyPage>
      <nav className="pt-6">
        <Link to="/archive" className="font-semibold underline">
          All stories
        </Link>
      </nav>
      {problem === 'missing' && <p>This story was not found. It may have been deleted.</p>}
      {problem === 'unreachable' && (
        <div role="alert">
          <p>The story could not be loaded.</p>
          <button type="button" onClick={reload} className="mt-3 cursor-pointer font-bold underline">
            Try again
          </button>
        </div>
      )}
      {!problem && !story && <p>Loading…</p>}
      {!problem && story && <StoryDetails key={story.id} story={story} onChanged={reload} />}
    </FamilyPage>
  )
}

function StoryDetails({ story, onChanged }) {
  const ready = story.status === 'ready'
  return (
    <>
      <header>
        <h1 className="text-4xl font-bold">
          {ready ? (story.title ?? 'Untitled story') : `A story from ${story.elder_name}`}
        </h1>
        <p className="mt-3 text-stone-700">
          Told by <span lang="hi">{story.elder_name}</span> · {formatDate(story.started_at)}
        </p>
      </header>

      {story.status === 'processing' && (
        <p role="status" className="rounded-xl bg-amber-200 p-5">
          {STATUS_TEXT.processing} This page updates by itself.
        </p>
      )}
      {story.status === 'failed' && <FailedStory story={story} onRetried={onChanged} />}
      {ready && story.summary && <p className="leading-relaxed">{story.summary}</p>}
      {ready && story.quote && (
        <blockquote className="border-l-4 border-green-800 pl-5">
          <p lang={story.language_code} className="text-2xl font-semibold leading-relaxed">
            “{story.quote}”
          </p>
          {story.quote_translation && (
            <p className="mt-2 text-stone-700">Translation: {story.quote_translation}</p>
          )}
        </blockquote>
      )}

      <section className="flex flex-col gap-6">
        <h2 className="text-2xl font-bold">In their own words</h2>
        {story.answers.length === 0 && <p>Nothing was recorded in this conversation.</p>}
        {story.answers.map((answer) => (
          <Answer key={answer.turn_id} answer={answer} language={story.language_code} />
        ))}
      </section>

      <AskBack story={story} onAsked={onChanged} />

      <DeleteStory storyId={story.id} />
    </>
  )
}

function Answer({ answer, language }) {
  return (
    <article className="flex flex-col gap-3 rounded-xl border-2 border-stone-300 bg-white p-5">
      {answer.question && (
        <p lang={language} className="text-lg text-stone-700">
          {answer.question}
        </p>
      )}
      {answer.text ? (
        <p lang={language} className="text-2xl leading-relaxed">
          {answer.text}
        </p>
      ) : (
        <p className="text-stone-700">Kathan could not understand this answer.</p>
      )}
      {answer.translation && <p className="leading-relaxed">{answer.translation}</p>}
      {answer.has_audio && (
        <audio controls preload="none" src={audioUrl(answer.turn_id)} className="w-full" />
      )}
    </article>
  )
}

function FailedStory({ story, onRetried }) {
  const [waiting, setWaiting] = useState(false)
  const [problem, setProblem] = useState('')

  async function retry() {
    setProblem('')
    setWaiting(true)
    try {
      // Ending a call again restarts a failed story from its last finished step.
      await endCall(story.call_id)
      onRetried()
    } catch {
      setProblem('That did not work. Please try again.')
      setWaiting(false)
    }
  }

  return (
    <div role="alert" className="rounded-xl bg-red-100 p-5">
      <p>{STATUS_TEXT.failed} The recordings are safe.</p>
      <button
        type="button"
        onClick={retry}
        disabled={waiting}
        className="mt-3 cursor-pointer font-bold underline disabled:cursor-default"
      >
        {waiting ? 'Starting…' : 'Try again'}
      </button>
      <p>{problem}</p>
    </div>
  )
}

function DeleteStory({ storyId }) {
  const [asking, setAsking] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [problem, setProblem] = useState('')
  const navigate = useNavigate()

  async function remove() {
    setProblem('')
    setDeleting(true)
    try {
      await deleteStory(storyId)
    } catch (error) {
      // 404 means it is already gone, which is what was asked for.
      if (error.status !== 404) {
        setProblem('The story was not deleted. Please try again.')
        setDeleting(false)
        return
      }
    }
    navigate('/archive', { replace: true })
  }

  if (!asking) {
    return (
      <button
        type="button"
        onClick={() => setAsking(true)}
        className="cursor-pointer self-start font-semibold text-red-800 underline"
      >
        Delete this story
      </button>
    )
  }
  return (
    <div className="rounded-xl border-2 border-red-800 p-5">
      <p>
        Delete this story, its words, its recordings and its questions? This cannot be undone.
      </p>
      <div className="mt-4 flex flex-wrap gap-4">
        <button
          type="button"
          onClick={remove}
          disabled={deleting}
          className="cursor-pointer rounded-full bg-red-800 px-6 py-3 font-bold text-white disabled:cursor-default disabled:bg-stone-600"
        >
          {deleting ? 'Deleting…' : 'Yes, delete'}
        </button>
        <button
          type="button"
          onClick={() => setAsking(false)}
          disabled={deleting}
          className="cursor-pointer rounded-full border-2 border-stone-900 px-6 py-3 font-bold"
        >
          Keep it
        </button>
      </div>
      <p role="alert" className="mt-3 font-semibold text-red-800">
        {problem}
      </p>
    </div>
  )
}
