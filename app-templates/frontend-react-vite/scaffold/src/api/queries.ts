import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";
import type { NewNote } from "./types";

// Server state lives in TanStack Query, keyed here; components call these hooks, never the client directly. A
// mutation invalidates what it changed, so every view of a note stays fresh.

export const keys = {
  notes: ["notes"] as const,
  note: (id: string) => ["notes", id] as const,
};

export const useNotes = () => useQuery({ queryKey: keys.notes, queryFn: () => api.listNotes() });

export const useNote = (id: string) => useQuery({ queryKey: keys.note(id), queryFn: () => api.getNote(id) });

export function useCreateNote() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (note: NewNote) => api.createNote(note),
    onSuccess: (note) => {
      client.setQueryData(keys.note(note.id), note);
      return client.invalidateQueries({ queryKey: keys.notes, exact: true });
    },
  });
}

export function useSummarizeNote(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => api.summarizeNote(id),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.notes }),
  });
}
