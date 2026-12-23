-- M5 (B30–B32): audit export and bookmark actions. Opaque identifiers only, as before.
alter table curamind.audit_events drop constraint audit_events_action_check;
alter table curamind.audit_events add constraint audit_events_action_check
  check (action in ('run.create', 'run.cancel', 'run.retry', 'run.complete', 'run.fail', 'run.delete', 'run.save',
                    'run.unsave', 'run.expire', 'run.export', 'bookmark.add', 'bookmark.remove'));

insert into curamind.schema_migrations (version) values ('20261222000200_audit_actions');
