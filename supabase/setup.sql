-- What to Watch: shared "seen" / "not interested" lists.
-- Paste this whole file into Supabase: SQL Editor -> New query -> Run.

create table if not exists public.marks (
  id          text primary key,                 -- catalogue id, e.g. "tv:1396" or "movie:238"
  status      text not null check (status in ('seen', 'not_interested')),
  title       text,
  marked_by   text,
  updated_at  timestamptz not null default now()
);

alter table public.marks enable row level security;

-- Only signed-in users can read or change the lists. Public sign-ups must be turned off
-- (Authentication -> Sign In / Providers -> "Allow new users to sign up" off), so the only
-- signed-in users are the accounts you create yourself.
drop policy if exists "signed-in users" on public.marks;
create policy "signed-in users" on public.marks
  for all to authenticated using (true) with check (true);

revoke all on public.marks from anon;
grant select, insert, update, delete on public.marks to authenticated;
