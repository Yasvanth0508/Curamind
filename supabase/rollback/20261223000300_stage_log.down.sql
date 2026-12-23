alter table curamind.runs drop column if exists stage_log;
delete from curamind.schema_migrations where version = '20261223000300_stage_log';
