import { createContext, useCallback, useContext, useRef, useState, type ReactNode } from 'react'

interface Note {
  id: number
  text: string
  tone: 'info' | 'error'
}

const Ctx = createContext<(text: string, tone?: Note['tone']) => void>(() => {})

export function useNotify() {
  return useContext(Ctx)
}

export function NoticeProvider({ children }: { children: ReactNode }) {
  const [notes, setNotes] = useState<Note[]>([])
  const nextId = useRef(1)
  const notify = useCallback((text: string, tone: Note['tone'] = 'info') => {
    const id = nextId.current++
    setNotes((n) => [...n.slice(-2), { id, text, tone }])
    window.setTimeout(() => setNotes((n) => n.filter((x) => x.id !== id)), tone === 'error' ? 7000 : 4000)
  }, [])
  return (
    <Ctx.Provider value={notify}>
      {children}
      <div className="notices" aria-live="polite" role="status">
        {notes.map((n) => (
          <div key={n.id} className={`notice notice-${n.tone}`}>
            {n.text}
            <button type="button" className="notice-close" aria-label="Dismiss" onClick={() => setNotes((x) => x.filter((y) => y.id !== n.id))}>
              ×
            </button>
          </div>
        ))}
      </div>
    </Ctx.Provider>
  )
}
