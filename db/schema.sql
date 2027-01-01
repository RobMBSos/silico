create table if not exists experiments (
    id          bigint generated always as identity primary key,
    ts          timestamptz not null,
    task        text not null,
    domain      text not null,
    agent       text not null,
    status      text not null,  -- baseline | keep | discard | noop | violation | timeout
    passed      boolean,
    score       double precision,
    hypothesis  text,
    commit_sha  text,
    run_id      text,
    duration_s  real,
    metrics     jsonb,
    failed      jsonb,
    diff        text
);
create index if not exists experiments_task_ts on experiments (task, ts);
