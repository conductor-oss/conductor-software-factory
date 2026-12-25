package store

import (
	"context"
	"database/sql"
	"errors"
	"math"
	"time"

	"example.com/app/internal/domain"
)

// Notes is the notes repository (domain.Repository). Its SQL is the same on SQLite and PostgreSQL.
type Notes struct {
	DB *DB
}

const noteColumns = `id, title, body, word_count, created_at`

type scanner interface{ Scan(dest ...any) error }

func scanNote(row scanner) (domain.Note, error) {
	var n domain.Note
	var words sql.NullInt64
	err := row.Scan(&n.ID, &n.Title, &n.Body, &words, &n.CreatedAt)
	if errors.Is(err, sql.ErrNoRows) {
		return n, domain.ErrNotFound
	}
	if words.Valid {
		w := int(words.Int64)
		n.WordCount = &w
	}
	n.CreatedAt = n.CreatedAt.UTC()
	return n, err
}

func (s Notes) Insert(ctx context.Context, n domain.NewNote) (domain.Note, error) {
	// The time is the service's, not the database's: both dialects store and return it the same way.
	return scanNote(s.DB.QueryRowContext(ctx,
		`insert into notes (title, body, created_at) values ($1, $2, $3) returning `+noteColumns,
		n.Title, n.Body, time.Now().UTC().Truncate(time.Microsecond)))
}

func (s Notes) Get(ctx context.Context, id int64) (domain.Note, error) {
	return scanNote(s.DB.QueryRowContext(ctx, `select `+noteColumns+` from notes where id = $1`, id))
}

func (s Notes) List(ctx context.Context, limit int, before *int64) ([]domain.Note, error) {
	cursor := int64(math.MaxInt64)
	if before != nil {
		cursor = *before
	}
	rows, err := s.DB.QueryContext(ctx,
		`select `+noteColumns+` from notes where id < $1 order by id desc limit $2`, cursor, limit)
	if err != nil {
		return nil, err
	}
	defer func() { _ = rows.Close() }()
	var out []domain.Note
	for rows.Next() {
		n, err := scanNote(rows)
		if err != nil {
			return nil, err
		}
		out = append(out, n)
	}
	return out, rows.Err()
}

func (s Notes) SetWordCount(ctx context.Context, id int64, words int) error {
	res, err := s.DB.ExecContext(ctx, `update notes set word_count = $1 where id = $2`, words, id)
	if err != nil {
		return err
	}
	n, err := res.RowsAffected()
	if err != nil {
		return err
	}
	if n == 0 {
		return domain.ErrNotFound
	}
	return nil
}
