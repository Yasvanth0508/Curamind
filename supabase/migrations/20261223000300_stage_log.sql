-- Stage timeline for accurate progress display: [{"stage": "preparing", "at": "<timestamptz>"}, ...]
-- Written only by the worker (users have no UPDATE grant on this column).
alter table curamind.runs add column stage_log jsonb not null default '[]'::jsonb;

insert into curamind.schema_migrations (version) values ('20261223000300_stage_log');
