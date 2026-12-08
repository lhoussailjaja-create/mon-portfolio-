-- Mon Portfolio: direct private Supabase storage, no Drive.
-- Run in the Supabase SQL editor. Does not delete or migrate any existing data.
begin;
create table if not exists public.portfolio_state_v1 (
  user_id uuid primary key references auth.users(id) on delete cascade,
  revision bigint not null default 1 check (revision > 0),
  payload jsonb not null check (
    jsonb_typeof(payload) = 'object'
    and payload ?& array['positions','operations','dividends','snapshots']
    and jsonb_typeof(payload->'positions') = 'array'
    and jsonb_typeof(payload->'operations') = 'array'
    and jsonb_typeof(payload->'dividends') = 'array'
    and jsonb_typeof(payload->'snapshots') = 'array'
  ),
  updated_at timestamptz not null default now()
);
alter table public.portfolio_state_v1 enable row level security;
revoke all on public.portfolio_state_v1 from public, anon, authenticated;
grant select, insert, update on public.portfolio_state_v1 to authenticated;
drop policy if exists portfolio_read_own on public.portfolio_state_v1;
create policy portfolio_read_own on public.portfolio_state_v1 for select to authenticated using (auth.uid() = user_id);
drop policy if exists portfolio_insert_own on public.portfolio_state_v1;
create policy portfolio_insert_own on public.portfolio_state_v1 for insert to authenticated with check (auth.uid() = user_id);
drop policy if exists portfolio_update_own on public.portfolio_state_v1;
create policy portfolio_update_own on public.portfolio_state_v1 for update to authenticated using (auth.uid() = user_id) with check (auth.uid() = user_id);
create or replace function public.portfolio_save_v1(p_expected bigint, p_payload jsonb)
returns bigint language plpgsql security invoker set search_path = '' as $$
declare v_user uuid := auth.uid(); v_revision bigint;
begin
  if v_user is null then raise exception 'Authentication required'; end if;
  if p_expected is null then
    insert into public.portfolio_state_v1(user_id,payload) values(v_user,p_payload)
    on conflict(user_id) do nothing returning revision into v_revision;
  else
    update public.portfolio_state_v1 set payload=p_payload, revision=revision+1, updated_at=now()
    where user_id=v_user and revision=p_expected returning revision into v_revision;
  end if;
  if v_revision is null then raise exception 'Concurrent modification'; end if;
  return v_revision;
end;
$$;
revoke all on function public.portfolio_save_v1(bigint,jsonb) from public, anon;
grant execute on function public.portfolio_save_v1(bigint,jsonb) to authenticated;
commit;
