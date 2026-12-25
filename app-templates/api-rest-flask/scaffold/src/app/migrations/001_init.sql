create table notes (
    id {{id}},
    title text not null check (length(title) between 1 and 200),
    body text not null default '' check (length(body) <= 10000),
    created_at timestamptz not null default current_timestamp
);

create index notes_created_at_idx on notes (created_at desc, id desc);
