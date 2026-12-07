import { create } from 'zustand'
import { persist } from 'zustand/middleware'

interface NotebookColumnsState {
  sourcesCollapsed: boolean
  notesCollapsed: boolean
  flashcardsCollapsed: boolean
  toggleSources: () => void
  toggleNotes: () => void
  toggleFlashcards: () => void
  setSources: (collapsed: boolean) => void
  setNotes: (collapsed: boolean) => void
  setFlashcards: (collapsed: boolean) => void
}

export const useNotebookColumnsStore = create<NotebookColumnsState>()(
  persist(
    (set) => ({
      sourcesCollapsed: false,
      notesCollapsed: false,
      flashcardsCollapsed: false,
      toggleSources: () => set((state) => ({ sourcesCollapsed: !state.sourcesCollapsed })),
      toggleNotes: () => set((state) => ({ notesCollapsed: !state.notesCollapsed })),
      toggleFlashcards: () => set((state) => ({ flashcardsCollapsed: !state.flashcardsCollapsed })),
      setSources: (collapsed) => set({ sourcesCollapsed: collapsed }),
      setNotes: (collapsed) => set({ notesCollapsed: collapsed }),
      setFlashcards: (collapsed) => set({ flashcardsCollapsed: collapsed }),
    }),
    {
      name: 'notebook-columns-storage',
    }
  )
)
