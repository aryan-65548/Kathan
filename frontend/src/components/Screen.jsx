/** The plain page that every step of a call uses. */
export function Screen({ children }) {
  return (
    <main
      lang="hi"
      className="flex min-h-screen flex-col items-center justify-center gap-10 bg-amber-50 p-6 text-center text-3xl font-semibold text-stone-900"
    >
      <h1 className="text-4xl font-bold">कथन</h1>
      <div className="flex max-w-2xl flex-col items-center gap-10">{children}</div>
    </main>
  )
}

export function BigButton({ onClick, disabled = false, color = 'bg-green-800', children }) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      className={`${color} min-w-44 cursor-pointer touch-manipulation rounded-full px-10 py-7 text-4xl font-bold text-white shadow-lg disabled:cursor-default disabled:bg-stone-600`}
    >
      {children}
    </button>
  )
}

export function SmallButton({ onClick, disabled = false, color = 'border-stone-900', children }) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      className={`${color} cursor-pointer touch-manipulation rounded-full border-2 px-8 py-4 text-2xl font-semibold disabled:invisible`}
    >
      {children}
    </button>
  )
}
