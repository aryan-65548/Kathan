import { useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { createCall } from '../api.js'

const MAX_TOPICS = 10

const FIELDS = [
  {
    name: 'elder_name',
    label: 'Elder’s name',
    example: 'कमला',
  },
  {
    name: 'address_as',
    label: 'What should Kathan call them?',
    example: 'दादी',
    hint: 'For example दादी, नाना or a name. Kathan adds जी.',
  },
  {
    name: 'family_name',
    label: 'Your name',
    example: 'रोहन',
    hint: 'Kathan will say that you asked for this conversation.',
  },
  {
    name: 'recipients',
    label: 'Who will receive the story?',
    example: 'परिवार',
    hint: 'The elder hears this before they agree.',
  },
  {
    name: 'topics',
    label: 'Topics to ask about (optional)',
    example: 'बचपन, शादी, त्योहार',
    hint: `Up to ${MAX_TOPICS}, with commas between them.`,
    optional: true,
  },
]

export default function Setup() {
  const [saving, setSaving] = useState(false)
  const [problem, setProblem] = useState('')
  const navigate = useNavigate()

  async function save(event) {
    event.preventDefault()
    const { topics, ...details } = Object.fromEntries(new FormData(event.currentTarget))
    const topicList = topics
      .split(',')
      .map((topic) => topic.trim())
      .filter(Boolean)
    if (Object.values(details).some((value) => !value.trim())) {
      setProblem('Please fill in every box that is not optional.')
      return
    }
    if (topicList.length > MAX_TOPICS) {
      setProblem(`Please choose up to ${MAX_TOPICS} topics.`)
      return
    }

    setProblem('')
    setSaving(true)
    try {
      const call = await createCall({ ...details, topics: topicList })
      navigate(`/call/${call.id}`)
    } catch (error) {
      setProblem(
        error.status === 422
          ? 'Something is too long. Please shorten it and try again.'
          : 'This was not saved. Please check your connection and try again.',
      )
    } finally {
      setSaving(false)
    }
  }

  return (
    <main className="mx-auto flex min-h-screen max-w-xl flex-col gap-8 bg-amber-50 p-6 text-stone-900">
      <header className="pt-6">
        <h1 className="text-4xl font-bold">Set up a conversation</h1>
        <p className="mt-3 text-xl">
          Kathan speaks Hindi. Names sound best when you type them in Hindi letters.
        </p>
        <Link to="/archive" className="mt-3 inline-block text-xl font-semibold underline">
          See all stories
        </Link>
      </header>

      <form onSubmit={save} className="flex flex-col gap-6">
        {FIELDS.map((field) => (
          <Field key={field.name} {...field} />
        ))}
        <p role="alert" className="text-xl font-semibold text-red-800">
          {problem}
        </p>
        <button
          type="submit"
          disabled={saving}
          className="cursor-pointer rounded-full bg-green-800 px-8 py-4 text-2xl font-bold text-white disabled:cursor-default disabled:bg-stone-600"
        >
          {saving ? 'Saving…' : 'Save'}
        </button>
      </form>
    </main>
  )
}

function Field({ name, label, example, hint, optional = false }) {
  const hintId = `${name}-hint`
  return (
    <div className="flex flex-col gap-2">
      <label htmlFor={name} className="text-xl font-semibold">
        {label}
      </label>
      <input
        id={name}
        name={name}
        placeholder={example}
        required={!optional}
        maxLength={optional ? undefined : 100}
        autoComplete="off"
        aria-describedby={hint ? hintId : undefined}
        className="rounded-xl border-2 border-stone-500 bg-white px-4 py-3 text-xl placeholder:text-stone-500"
      />
      {hint && (
        <p id={hintId} className="text-lg text-stone-700">
          {hint}
        </p>
      )}
    </div>
  )
}
