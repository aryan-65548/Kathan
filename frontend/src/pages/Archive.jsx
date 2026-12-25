import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import { getStories } from '../api.js'
import FamilyPage, { formatDate, STATUS_TEXT } from '../components/FamilyPage.jsx'

export default function Archive() {
  const [stories, setStories] = useState(null)
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let left = false
    getStories()
      .then((found) => !left && setStories(found))
      .catch(() => !left && setFailed(true))
    return () => {
      left = true
    }
  }, [attempt])

  function retry() {
    setFailed(false)
    setAttempt(attempt + 1)
  }

  return (
    <FamilyPage>
      <header className="flex flex-wrap items-center justify-between gap-4 pt-6">
        <h1 className="text-4xl font-bold">Family stories</h1>
        <Link to="/setup" className="rounded-full bg-green-800 px-6 py-3 font-bold text-white">
          New conversation
        </Link>
      </header>
      {failed && (
        <div role="alert">
          <p>The stories could not be loaded.</p>
          <button type="button" onClick={retry} className="mt-3 cursor-pointer font-bold underline">
            Try again
          </button>
        </div>
      )}
      {!failed && !stories && <p>Loading…</p>}
      {!failed && stories?.length === 0 && (
        <p>No stories yet. A story appears here when a conversation ends.</p>
      )}
      {!failed && stories?.length > 0 && (
        <ul className="flex flex-col gap-4">
          {stories.map((story) => (
            <li key={story.id}>
              <Link
                to={`/story/${story.id}`}
                className="block rounded-xl border-2 border-stone-400 bg-white p-5"
              >
                <span className="block text-2xl font-bold">
                  {STATUS_TEXT[story.status] ?? story.title ?? 'Untitled story'}
                </span>
                <span className="mt-1 block text-lg text-stone-700">
                  <span lang="hi">{story.elder_name}</span> · {formatDate(story.started_at)}
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </FamilyPage>
  )
}
