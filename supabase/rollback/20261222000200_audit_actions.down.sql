-- Rollback for 20261222000200_audit_actions.sql (removes audit rows that use the new actions).
delete from curamind.audit_events where action in ('run.export', 'bookmark.add', 'bookmark.remove');
alter table curamind.audit_events drop constraint audit_events_action_check;
alter table curamind.audit_events add constraint audit_events_action_check
  check (action in ('run.create', 'run.cancel', 'run.retry', 'run.complete', 'run.fail', 'run.delete', 'run.save',
                    'run.unsave', 'run.expire'));
delete from curamind.schema_migrations where version = '20261222000200_audit_actions';
