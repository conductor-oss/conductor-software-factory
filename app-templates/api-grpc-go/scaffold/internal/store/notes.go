package store

import (
	"context"
	"database/sql"
	"errors"
	"math"
	"time"
)

// ErrNotFound is returned when no row has the id asked for.
var ErrNotFound = errors.New("not found")

// Note is one stored note.
type Note struct {
	ID         int64
	Title      string
	Body       string
	CreateTime time.Time
}

// Notes is the notes repository (service.NotesRepository). Its SQL is the same on SQLite and PostgreSQL.
type Notes struct {
	DB *DB
}

const noteColumns = `id, title, body, create_time`

type scanner interface{ Scan(dest ...any) error }

func scanNote(row scanner) (Note, error) {
	var n Note
	err := row.Scan(&n.ID, &n.Title, &n.Body, &n.CreateTime)
	if errors.Is(err, sql.ErrNoRows) {
		return n, ErrNotFound
	}
	n.CreateTime = n.CreateTime.UTC()
	return n, err
}

// Insert stores a note and returns it with its id and creation time.
func (s Notes) Insert(ctx context.Context, title, body string) (Note, error) {
	return scanNote(s.DB.QueryRowContext(ctx,
		`insert into notes (title, body, create_time) values ($1, $2, $3) returning `+noteColumns,
		title, body, time.Now().UTC().Truncate(time.Microsecond)))
}

// Get returns one note, or ErrNotFound.
func (s Notes) Get(ctx context.Context, id int64) (Note, error) {
	return scanNote(s.DB.QueryRowContext(ctx, `select `+noteColumns+` from notes where id = $1`, id))
}

// List returns up to limit notes with an id below before (0: from the newest), newest first.
func (s Notes) List(ctx context.Context, limit int, before int64) ([]Note, error) {
	if before <= 0 {
		before = math.MaxInt64
	}
	rows, err := s.DB.QueryContext(ctx,
		`select `+noteColumns+` from notes where id < $1 order by id desc limit $2`, before, limit)
	if err != nil {
		return nil, err
	}
	defer func() { _ = rows.Close() }()
	var out []Note
	for rows.Next() {
		n, err := scanNote(rows)
		if err != nil {
			return nil, err
		}
		out = append(out, n)
	}
	return out, rows.Err()
}
