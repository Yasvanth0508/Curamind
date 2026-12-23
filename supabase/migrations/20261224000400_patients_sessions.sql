-- Patient-centred workspace: clinician → patients (case label + structured context, entered once)
--                                      → sessions (chats about that patient) → runs (queries).
--
-- * A run in a session stores a snapshot of the patient context it used (original_input), so the
--   search worker is unchanged and earlier answers stay reproducible after the context is edited.
-- * Synthetic cases only: labels and context are validated by the API (no names, MRNs, contacts, dates).
-- * Patients and sessions persist until the owner deletes them; deleting cascades to sessions and runs.
--   Runs that belong to a session are kept 30 days (quick searches keep the 24 h / saved 30 d rule).

-- ---------------------------------------------------------------------------- patients
create table curamind.patients (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references auth.users (id) on delete cascade,
  label text not null check (char_length(btrim(label)) between 1 and 80),
  context jsonb not null default '{}'::jsonb,
  context_version integer not null default 1 check (context_version >= 1),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint patients_id_owner unique (id, owner_id)
);
create index patients_owner_updated on curamind.patients (owner_id, updated_at desc);

-- ---------------------------------------------------------------------------- sessions
create table curamind.sessions (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null,
  patient_id uuid not null,
  title text check (title is null or char_length(title) between 1 and 160),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint sessions_id_owner unique (id, owner_id),
  constraint sessions_patient foreign key (patient_id, owner_id)
    references curamind.patients (id, owner_id) on delete cascade
);
create index sessions_patient_updated on curamind.sessions (patient_id, updated_at desc);
create index sessions_owner on curamind.sessions (owner_id);

-- ---------------------------------------------------------------------------- runs → session / patient
alter table curamind.runs add column session_id uuid;
alter table curamind.runs add column patient_id uuid;
alter table curamind.runs add column context_version integer;
alter table curamind.runs add constraint runs_session foreign key (session_id, owner_id)
  references curamind.sessions (id, owner_id) on delete cascade;
alter table curamind.runs add constraint runs_patient foreign key (patient_id, owner_id)
  references curamind.patients (id, owner_id) on delete cascade;
create index runs_session_created on curamind.runs (session_id, created_at) where session_id is not null;

-- A session run always carries its session's patient and the 30-day session retention.
create function curamind.bind_session_run() returns trigger
language plpgsql set search_path = '' as $$
declare
  v_patient uuid;
begin
  if new.session_id is null then
    return new;
  end if;
  select patient_id into v_patient from curamind.sessions where id = new.session_id and owner_id = new.owner_id;
  if v_patient is null then
    raise exception 'session not found' using errcode = 'foreign_key_violation';
  end if;
  new.patient_id := v_patient;
  new.expires_at := new.created_at + interval '30 days';
  return new;
end
$$;
create trigger runs_bind_session before insert on curamind.runs
  for each row execute function curamind.bind_session_run();

-- Unsaving a session run keeps the session retention instead of dropping to 24 hours.
create or replace function curamind.apply_retention() returns trigger
language plpgsql set search_path = '' as $$
begin
  if new.saved_at is not null then
    new.expires_at := greatest(new.saved_at + interval '30 days',
                               case when new.session_id is not null then new.created_at + interval '30 days' end);
  elsif new.session_id is not null then
    new.expires_at := new.created_at + interval '30 days';
  else
    new.expires_at := greatest(new.created_at + interval '24 hours', now() + interval '1 hour');
  end if;
  return new;
end
$$;

-- ---------------------------------------------------------------------------- audit actions
alter table curamind.audit_events drop constraint audit_events_action_check;
alter table curamind.audit_events add constraint audit_events_action_check
  check (action in ('run.create', 'run.cancel', 'run.retry', 'run.complete', 'run.fail', 'run.delete', 'run.save',
                    'run.unsave', 'run.expire', 'run.export', 'bookmark.add', 'bookmark.remove',
                    'patient.create', 'patient.update', 'patient.delete', 'session.create', 'session.delete'));

-- ---------------------------------------------------------------------------- Row Level Security
alter table curamind.patients enable row level security;
alter table curamind.sessions enable row level security;

create policy patients_select_own on curamind.patients for select to authenticated
  using (owner_id = (select auth.uid()));
create policy patients_insert_own on curamind.patients for insert to authenticated
  with check (owner_id = (select auth.uid()));
create policy patients_update_own on curamind.patients for update to authenticated
  using (owner_id = (select auth.uid())) with check (owner_id = (select auth.uid()));
create policy patients_delete_own on curamind.patients for delete to authenticated
  using (owner_id = (select auth.uid()));

create policy sessions_select_own on curamind.sessions for select to authenticated
  using (owner_id = (select auth.uid()));
create policy sessions_insert_own on curamind.sessions for insert to authenticated
  with check (owner_id = (select auth.uid()));
create policy sessions_update_own on curamind.sessions for update to authenticated
  using (owner_id = (select auth.uid())) with check (owner_id = (select auth.uid()));
create policy sessions_delete_own on curamind.sessions for delete to authenticated
  using (owner_id = (select auth.uid()));

-- ---------------------------------------------------------------------------- narrow grants
grant select, insert (owner_id, label, context), delete on curamind.patients to authenticated;
grant update (label, context, context_version, updated_at) on curamind.patients to authenticated;
grant select, insert (owner_id, patient_id, title), delete on curamind.sessions to authenticated;
grant update (title, updated_at) on curamind.sessions to authenticated;
grant insert (session_id, context_version) on curamind.runs to authenticated;
-- The worker only needs to read session links when purging; it never changes patients or sessions.
grant select on curamind.sessions to curamind_worker;

insert into curamind.schema_migrations (version) values ('20261224000400_patients_sessions');
