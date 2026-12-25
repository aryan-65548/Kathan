/** The plain page for the family. The elder uses Screen instead. */
export default function FamilyPage({ children }) {
  return (
    <main className="mx-auto flex min-h-screen max-w-2xl flex-col gap-8 bg-amber-50 p-6 text-xl text-stone-900">
      {children}
    </main>
  )
}

/** What the family sees when a story is not ready. */
export const STATUS_TEXT = {
  processing: 'This story is being prepared.',
  failed: 'This story could not be prepared.',
}

export function formatDate(value) {
  return value ? new Date(value).toLocaleDateString('en-IN', { dateStyle: 'long' }) : ''
}
