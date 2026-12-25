# Notes

A small note-keeping service: one Node process (no dependencies), one JSON file under `data/`, a web page
and a JSON API.

## Run it

```
PORT=3000 node server.js
```

It listens on `127.0.0.1:$PORT`. `GET /health` answers `200 {"ok": true}` once it is up. All state is in
`data/` in the directory it is started from.

## What it must do

### API

- **R1** `POST /api/notes` with `{"title", "body"}` creates a note and answers `201` with the note:
  `{"id", "title", "body", "version": 1, "archived": false}`. `title` is required: a string of 1 to 200
  characters (code points) that is not only white space. `body` is a string and may be left out; it is
  then empty. Anything else is `400`.
- **R2** `GET /api/notes/<id>` answers `200` with the note, or `404` when there is no such note. An id is
  a positive whole number of at most 2^53 - 1; any other id is `404` on every route and with every method.
- **R3** `GET /api/notes?limit=&offset=` answers `200 {"total", "items"}`: the notes that are not archived,
  by id. An archived note never appears in this list. `limit` is 1 to 200 (50 when left out) and `offset`
  is 0 or more; anything else is `400`.
- **R4** `PUT /api/notes/<id>` with `{"title"?, "body"?, "version"}` updates the note when `version` is the
  note's current version, and answers `200` with the new version. A stale `version` is rejected with `409`.
  Of two requests that send the same `version`, exactly one succeeds: an update is never lost. A `title`
  it sends follows the rule of R1.
- **R5** Any JSON object up to 1 MiB is accepted as a body; a larger body is `413`, answered as soon as it
  is larger, and a body that is not a JSON object (no body, bytes that are not UTF-8, text that is not
  JSON, a JSON value that is not an object) is `400`. No request makes the service answer `500`.
- **R6** `DELETE /api/notes/<id>` answers `204`, or `404` when there is no such note.
- **R7** `POST /api/notes/<id>/archive` archives a note (`200`, `"archived": true`); archiving it again is `409`.
- **R8** `POST /api/notes/<id>/rename` with `{"title"}` renames a note, archived or not, and changes nothing
  else about it: an archived note stays archived.
- **R9** `GET /api/notes/<id>/export` downloads the note as text.
- **R9a** A method a route does not have is `405`, the `/export`, `/archive` and `/rename` routes included.
  A path with anything after those is `404`.

### Reliability

- **R10** Durability: a note is on disk before its request is answered. After a crash and a restart, every
  note the service acknowledged is still there, unchanged.
- **R10a** A write that cannot reach the disk is not acknowledged: the service stops, and the request gets
  no answer. A data file that cannot be read is never replaced: the service refuses to start and leaves it
  as it is.
- **R11** After a crash the service starts again with no manual step.
- **R12** The service does not leak: memory and open files do not grow with the number of requests.

### Performance

- **R13** With 10 clients, the 95th percentile of `GET /api/notes` is under 200 ms.

### The page

- **R14** `GET /` shows every note that is not archived, however many, and a form; adding a note with the
  form shows it in the list without a reload. An add that is rejected or fails is said on the page, what
  was typed is kept, and one click adds one note.
- **R15** The page meets WCAG 2.1 AA and is usable at 390 pixels wide: nothing is clipped and nothing
  scrolls sideways.
