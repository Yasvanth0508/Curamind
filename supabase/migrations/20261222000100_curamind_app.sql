-- CuraMind private application data (Milestone M3: B16 tables, B17 Row Level Security)
--
-- Design notes
-- * Own schema `curamind`, not `public`: it is not exposed through the Supabase REST API, so the only
--   path to these rows is the FastAPI backend. RLS is still enforced as defence in depth.
-- * FastAPI connects as `postgres` (BYPASSRLS) and, per transaction, runs
--   `SET LOCAL ROLE authenticated` + transaction-local JWT claims, so auth.uid() is the verified user
--   and every policy below applies. The worker uses `SET LOCAL ROLE curamind_worker`.
-- * Users never write run state, scores or results; only the worker does. Users may create runs,
--   save/unsave, cancel (through a checked function), delete terminal runs and manage bookmarks.
-- * Evidence tables (documents, evidence_chunks, ...) are shared and untouched.

create schema if not exists curamind;
revoke all on schema curamind from public;
revoke all on schema curamind from anon;

do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'curamind_worker') then
    create role curamind_worker nologin nobypassrls;
  end if;
end
$$;
grant curamind_worker to postgres;
grant usage on schema curamind to authenticated, curamind_worker;

create table curamind.schema_migrations (
  version text primary key,
  applied_at timestamptz not null default now()
);

-- ---------------------------------------------------------------------------- profiles
create table curamind.profiles (
  user_id uuid primary key references auth.users (id) on delete cascade,
  display_name text check (display_name is null or char_length(display_name) <= 120),
  terms_version text check (terms_version is null or char_length(terms_version) <= 40),
  created_at timestamptz not null default now()
);

-- ---------------------------------------------------------------------------- runs
create table curamind.runs (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references auth.users (id) on delete cascade,
  parent_run_id uuid references curamind.runs (id) on delete set null,
  snapshot_hash text not null check (char_length(snapshot_hash) = 64),
  request_key text not null check (char_length(request_key) between 8 and 128),
  request_hash text not null check (char_length(request_hash) = 64),
  state text not null default 'queued'
    check (state in ('queued', 'running', 'completed', 'partial', 'empty', 'failed', 'cancelled')),
  stage text not null default 'queued'
    check (stage in ('queued', 'preparing', 'searching', 'ranking', 'done')),
  revision integer not null default 1,
  question text check (question is null or char_length(question) between 1 and 2000),
  original_input jsonb,
  normalized_input jsonb,
  top_k smallint not null check (top_k between 1 and 20),
  query_payload jsonb,
  method_status jsonb,
  result_meta jsonb,
  error_code text check (error_code is null or char_length(error_code) <= 64),
  error_retryable boolean,
  attempts smallint not null default 0,
  max_attempts smallint not null default 2 check (max_attempts between 1 and 5),
  available_at timestamptz not null default now(),
  lease_token uuid,
  lease_until timestamptz,
  cancel_requested_at timestamptz,
  created_at timestamptz not null default now(),
  started_at timestamptz,
  finished_at timestamptz,
  saved_at timestamptz,
  expires_at timestamptz not null default now() + interval '24 hours',
  purged_at timestamptz,
  constraint runs_owner_request_key unique (owner_id, request_key),
  constraint runs_id_owner unique (id, owner_id)
);
create index runs_owner_created on curamind.runs (owner_id, created_at desc);
create index runs_queue on curamind.runs (available_at, created_at) where state = 'queued';
create index runs_leases on curamind.runs (lease_until) where state = 'running';
create index runs_expiry on curamind.runs (expires_at) where purged_at is null;

-- Retention follows the saved flag: saved runs keep 30 days, unsaved runs 24 hours from creation
-- (at least one more hour when a run is unsaved late). Users cannot set expires_at directly.
create function curamind.apply_retention() returns trigger
language plpgsql set search_path = '' as $$
begin
  if new.saved_at is not null then
    new.expires_at := new.saved_at + interval '30 days';
  else
    new.expires_at := greatest(new.created_at + interval '24 hours', now() + interval '1 hour');
  end if;
  return new;
end
$$;
create trigger runs_retention before update of saved_at on curamind.runs
  for each row when (old.saved_at is distinct from new.saved_at)
  execute function curamind.apply_retention();

-- ---------------------------------------------------------------------------- run_items
create table curamind.run_items (
  run_id uuid not null,
  owner_id uuid not null,
  rank smallint not null check (rank between 1 and 100),
  chunk_id text not null check (char_length(chunk_id) <= 128),
  document_id text not null check (char_length(document_id) <= 128),
  final_score double precision not null,
  retrieval_methods text[] not null default '{}',
  retrieval_scores jsonb,
  ranking_factors jsonb,
  effective_weights jsonb,
  item jsonb not null, -- presentation copy of pinned evidence (title, section, DOI, excerpt)
  primary key (run_id, rank),
  constraint run_items_chunk unique (run_id, chunk_id),
  constraint run_items_run foreign key (run_id, owner_id)
    references curamind.runs (id, owner_id) on delete cascade
);
create index run_items_owner on curamind.run_items (owner_id);

-- ---------------------------------------------------------------------------- bookmarks
create table curamind.bookmarks (
  owner_id uuid not null references auth.users (id) on delete cascade,
  snapshot_hash text not null check (char_length(snapshot_hash) = 64),
  chunk_id text not null check (char_length(chunk_id) <= 128),
  created_at timestamptz not null default now(),
  primary key (owner_id, snapshot_hash, chunk_id)
);

-- ---------------------------------------------------------------------------- audit_events
-- Opaque identifiers and outcomes only: never questions, patient context or evidence text.
create table curamind.audit_events (
  event_id bigint generated always as identity primary key,
  owner_id uuid not null references auth.users (id) on delete cascade,
  run_id uuid,
  action text not null check (action in ('run.create', 'run.cancel', 'run.retry', 'run.complete', 'run.fail',
                                          'run.delete', 'run.save', 'run.unsave', 'run.expire')),
  status text not null check (char_length(status) <= 40),
  at timestamptz not null default now()
);
create index audit_owner_at on curamind.audit_events (owner_id, at desc);

-- ---------------------------------------------------------------------------- Row Level Security
alter table curamind.profiles enable row level security;
alter table curamind.runs enable row level security;
alter table curamind.run_items enable row level security;
alter table curamind.bookmarks enable row level security;
alter table curamind.audit_events enable row level security;
alter table curamind.schema_migrations enable row level security; -- no policies: not readable by app roles

create policy profiles_select_own on curamind.profiles for select to authenticated
  using (user_id = (select auth.uid()));
create policy profiles_update_own on curamind.profiles for update to authenticated
  using (user_id = (select auth.uid())) with check (user_id = (select auth.uid()));

create policy runs_select_own on curamind.runs for select to authenticated
  using (owner_id = (select auth.uid()));
create policy runs_insert_own on curamind.runs for insert to authenticated
  with check (owner_id = (select auth.uid()) and state = 'queued');
create policy runs_update_own on curamind.runs for update to authenticated
  using (owner_id = (select auth.uid()) and purged_at is null and expires_at > now())
  with check (owner_id = (select auth.uid()));
create policy runs_delete_own_terminal on curamind.runs for delete to authenticated
  using (owner_id = (select auth.uid()) and state in ('completed', 'partial', 'empty', 'failed', 'cancelled'));
create policy runs_worker on curamind.runs for all to curamind_worker using (true) with check (true);

create policy run_items_select_own on curamind.run_items for select to authenticated
  using (owner_id = (select auth.uid()));
create policy run_items_worker on curamind.run_items for all to curamind_worker using (true) with check (true);

create policy bookmarks_select_own on curamind.bookmarks for select to authenticated
  using (owner_id = (select auth.uid()));
create policy bookmarks_insert_own on curamind.bookmarks for insert to authenticated
  with check (owner_id = (select auth.uid()));
create policy bookmarks_delete_own on curamind.bookmarks for delete to authenticated
  using (owner_id = (select auth.uid()));

create policy audit_select_own on curamind.audit_events for select to authenticated
  using (owner_id = (select auth.uid()));
create policy audit_insert_own on curamind.audit_events for insert to authenticated
  with check (owner_id = (select auth.uid()));
create policy audit_worker on curamind.audit_events for all to curamind_worker using (true) with check (true);

-- ---------------------------------------------------------------------------- narrow grants
grant select, update (display_name) on curamind.profiles to authenticated;
grant select, delete on curamind.runs to authenticated;
grant insert (owner_id, parent_run_id, snapshot_hash, request_key, request_hash, question,
              original_input, normalized_input, top_k)
  on curamind.runs to authenticated;
grant update (saved_at) on curamind.runs to authenticated;
grant select on curamind.run_items to authenticated;
grant select, insert, delete on curamind.bookmarks to authenticated;
grant select, insert (owner_id, run_id, action, status) on curamind.audit_events to authenticated;

grant select, update, delete on curamind.runs to curamind_worker;
grant select, insert, delete on curamind.run_items to curamind_worker;
grant select, insert (owner_id, run_id, action, status) on curamind.audit_events to curamind_worker;
grant usage on all sequences in schema curamind to authenticated, curamind_worker;

-- ---------------------------------------------------------------------------- functions
-- Cancel: queued runs stop immediately; running runs get a cancel request the worker honours
-- before publishing. Returns the resulting state, or null when the run is not the caller's.
create function curamind.cancel_run(p_run uuid) returns text
language plpgsql security definer set search_path = '' as $$
declare
  v_state text;
begin
  update curamind.runs
     set state = case when state = 'queued' then 'cancelled' else state end,
         stage = case when state = 'queued' then 'done' else stage end,
         finished_at = case when state = 'queued' then now() else finished_at end,
         cancel_requested_at = coalesce(cancel_requested_at, now()),
         revision = revision + 1
   where id = p_run and owner_id = auth.uid() and state in ('queued', 'running')
  returning state into v_state;
  if v_state is null then
    select state into v_state from curamind.runs where id = p_run and owner_id = auth.uid();
  end if;
  return v_state;
end
$$;
revoke all on function curamind.cancel_run(uuid) from public;
grant execute on function curamind.cancel_run(uuid) to authenticated;

-- Profile row for every new account (Google or email). Terms version comes from sign-up metadata.
create function curamind.handle_new_user() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  insert into curamind.profiles (user_id, display_name, terms_version)
  values (new.id,
          left(coalesce(new.raw_user_meta_data ->> 'full_name', new.raw_user_meta_data ->> 'name'), 120),
          left(new.raw_user_meta_data ->> 'terms_version', 40))
  on conflict (user_id) do nothing;
  return new;
end
$$;
revoke all on function curamind.handle_new_user() from public;
create trigger curamind_on_auth_user_created after insert on auth.users
  for each row execute function curamind.handle_new_user();

insert into curamind.profiles (user_id, display_name, terms_version)
select id, left(coalesce(raw_user_meta_data ->> 'full_name', raw_user_meta_data ->> 'name'), 120),
       left(raw_user_meta_data ->> 'terms_version', 40)
  from auth.users
on conflict (user_id) do nothing;

insert into curamind.schema_migrations (version) values ('20261222000100_curamind_app');
