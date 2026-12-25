package conductor

import (
	"context"
	"fmt"

	"example.com/app/internal/domain"
)

// CountWordsTask is the task type of workflows/tasks/notes_count_words.json.
const CountWordsTask = "notes_count_words"

// CountWords is the notes_count_words worker: it reads noteId from the task's input, indexes the note through the
// domain and outputs its word count. Like an HTTP handler it only translates; the rule is domain.Notes.Index.
func CountWords(notes *domain.Notes) Execute {
	return func(ctx context.Context, input map[string]any) (map[string]any, error) {
		raw, ok := input["noteId"].(float64)
		if !ok || raw != float64(int64(raw)) {
			return nil, fmt.Errorf("noteId must be a note id, got %v", input["noteId"])
		}
		words, err := notes.Index(ctx, int64(raw))
		if err != nil {
			return nil, err
		}
		return map[string]any{"noteId": int64(raw), "wordCount": words}, nil
	}
}
