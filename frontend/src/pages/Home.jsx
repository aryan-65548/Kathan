import { useEffect, useState } from 'react'
import { getHealth } from '../api.js'

const messages = {
  checking: 'Checking the backend…',
  healthy: 'Backend is healthy',
  down: 'Backend is not reachable',
}

const colors = {
  checking: 'text-stone-600',
  healthy: 'text-green-800',
  down: 'text-red-800',
}

export default function Home() {
  const [status, setStatus] = useState('checking')

  useEffect(() => {
    getHealth()
      .then((data) => setStatus(data.status === 'ok' ? 'healthy' : 'down'))
      .catch(() => setStatus('down'))
  }, [])

  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-4 bg-amber-50 p-6 text-center text-stone-900">
      <h1 className="text-5xl font-bold">Kathan</h1>
      <p className="text-xl">Preserving family stories, one call at a time.</p>
      <p role="status" className={`text-xl font-semibold ${colors[status]}`}>
        {messages[status]}
      </p>
    </main>
  )
}
