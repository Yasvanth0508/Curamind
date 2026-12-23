-- Drop the five legacy Part 1 pipeline tables from `public` (never used by the running app).
-- Kept: documents, evidence_chunks, chunk_embeddings (the evidence library every search reads).
-- Safety: aborts unless every table is empty. Restore: 20261224_drop_legacy_public_tables.restore.sql
begin;
do $$
declare
  t text;
  n bigint;
begin
  foreach t in array array['evidence_ranking', 'retrieval_results', 'clinical_queries', 'patient_context', 'patient_profiles'] loop
    if to_regclass('public.' || t) is not null then
      execute format('select count(*) from public.%I', t) into n;
      if n > 0 then
        raise exception 'public.% has % rows; refusing to drop', t, n;
      end if;
    end if;
  end loop;
end
$$;
-- Children before parents (foreign keys): rankings/results → queries → context → profiles.
drop table if exists public.evidence_ranking;
drop table if exists public.retrieval_results;
drop table if exists public.clinical_queries;
drop table if exists public.patient_context;
drop table if exists public.patient_profiles;
commit;
