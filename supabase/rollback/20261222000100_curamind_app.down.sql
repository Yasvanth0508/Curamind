-- Rollback for 20261222000100_curamind_app.sql. Removes ALL CuraMind private app data
-- (profiles, runs, results, bookmarks, audit). Shared evidence tables are not touched.
drop trigger if exists curamind_on_auth_user_created on auth.users;
drop schema if exists curamind cascade;
do $$
begin
  if exists (select 1 from pg_roles where rolname = 'curamind_worker') then
    revoke curamind_worker from postgres;
    drop role curamind_worker;
  end if;
end
$$;
