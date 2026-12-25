import { useState } from 'react'
import { Link } from 'react-router'
import { askQuestion } from '../api.js'

const INPUT = 'rounded-xl border-2 border-stone-500 bg-white px-4 py-3 placeholder:text-stone-500'

/** Lets the family send a question, which opens the elder's next conversation. */
export default function AskBack({ story, onAsked }) {
  const [saving, setSaving] = useState(false)
  const [problem, setProblem] = useState('')

  async function send(event) {
    event.preventDefault()
    const form = event.currentTarget
    const { asked_by: askedBy, text } = Object.fromEntries(new FormData(form))
    if (!askedBy.trim() || !text.trim()) {
      setProblem('Please fill in both boxes.')
      return
    }
    setProblem('')
    setSaving(true)
    try {
      await askQuestion(story.id, askedBy, text)
      form.reset()
      onAsked()
    } catch {
      setProblem('Your question was not saved. Please try again.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <section className="flex flex-col gap-5">
      <h2 className="text-2xl font-bold">
        Ask <span lang="hi">{story.elder_name}</span> a question
      </h2>
      {story.questions.map((question) => (
        <Question key={question.id} question={question} language={story.language_code} />
      ))}
      <form onSubmit={send} className="flex flex-col gap-4">
        <label htmlFor="asked_by" className="font-semibold">
          Your name
        </label>
        <input
          id="asked_by"
          name="asked_by"
          required
          maxLength={100}
          autoComplete="off"
          placeholder="रोहन"
          aria-describedby="asked-by-hint"
          className={INPUT}
        />
        <p id="asked-by-hint" className="text-lg text-stone-700">
          Kathan says this name aloud. It sounds best in Hindi letters.
        </p>
        <label htmlFor="question" className="font-semibold">
          Your question
        </label>
        <textarea
          id="question"
          name="text"
          required
          maxLength={300}
          rows={3}
          placeholder="What was your school like?"
          aria-describedby="question-hint"
          className={INPUT}
        />
        <p id="question-hint" className="text-lg text-stone-700">
          Write in English or Hindi. Kathan asks it in Hindi in a new conversation.
        </p>
        <p role="alert" className="font-semibold text-red-800">
          {problem}
        </p>
        <button
          type="submit"
          disabled={saving}
          className="cursor-pointer self-start rounded-full bg-green-800 px-6 py-3 font-bold text-white disabled:cursor-default disabled:bg-stone-600"
        >
          {saving ? 'Saving…' : 'Send question'}
        </button>
      </form>
    </section>
  )
}

function Question({ question, language }) {
  return (
    <article className="flex flex-col gap-2 rounded-xl border-2 border-stone-300 bg-white p-5">
      <p className="text-lg text-stone-700">
        <span lang="hi">{question.asked_by}</span> asked
      </p>
      <p>{question.text}</p>
      {question.translated_text !== question.text && (
        <p lang={language}>{question.translated_text}</p>
      )}
      <QuestionStatus question={question} />
    </article>
  )
}

function QuestionStatus({ question }) {
  if (question.answer_story_id) {
    return (
      <Link to={`/story/${question.answer_story_id}`} className="font-bold underline">
        See the conversation
      </Link>
    )
  }
  if (question.call_status === 'declined') {
    return <p className="text-stone-700">They did not want to talk this time.</p>
  }
  return (
    <div>
      <Link to={`/call/${question.call_id}`} className="font-bold underline">
        {question.call_status === 'active' ? 'Return to the conversation' : 'Start the conversation'}
      </Link>
      <p className="mt-1 text-lg text-stone-700">Open this on the phone or computer they will use.</p>
    </div>
  )
}
