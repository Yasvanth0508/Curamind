-- Rollback of 20261224000400_patients_sessions. Deletes all patients, sessions and session runs.
delete from curamind.runs where session_id is not null;
drop trigger if exists runs_bind_session on curamind.runs;
drop function if exists curamind.bind_session_run();
alter table curamind.runs drop constraint if exists runs_session;
alter table curamind.runs drop constraint if exists runs_patient;
drop index if exists curamind.runs_session_created;
alter table curamind.runs drop column if exists session_id;
alter table curamind.runs drop column if exists patient_id;
alter table curamind.runs drop column if exists context_version;
drop table if exists curamind.sessions;
drop table if exists curamind.patients;

create or replace function curamind.apply_retention() returns trigger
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

delete from curamind.audit_events where action like 'patient.%' or action like 'session.%';
alter table curamind.audit_events drop constraint audit_events_action_check;
alter table curamind.audit_events add constraint audit_events_action_check
  check (action in ('run.create', 'run.cancel', 'run.retry', 'run.complete', 'run.fail', 'run.delete', 'run.save',
                    'run.unsave', 'run.expire', 'run.export', 'bookmark.add', 'bookmark.remove'));

delete from curamind.schema_migrations where version = '20261224000400_patients_sessions';
