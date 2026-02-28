create extension if not exists "pgcrypto";

create table if not exists users (
  id uuid primary key default gen_random_uuid(),
  email text not null unique,
  full_name text not null,
  phone text
);

create table if not exists user_profiles (
  user_id uuid primary key references users(id) on delete cascade,
  cv_text text not null,
  skills text[] not null default '{}',
  work_history jsonb not null default '[]'::jsonb,
  personal_details jsonb not null default '{}'::jsonb
);

create table if not exists job_preferences (
  user_id uuid primary key references users(id) on delete cascade,
  job_titles text[] not null default '{}',
  salary_min integer not null default 0,
  salary_max integer not null default 0,
  location text not null,
  job_type text not null,
  industries_to_avoid text[] not null default '{}'
);

create table if not exists applications (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references users(id) on delete cascade,
  job_title text not null,
  company text not null,
  platform text not null,
  status text not null check (status in ('applied', 'flagged', 'skipped')),
  cover_letter text,
  applied_at timestamptz not null default now(),
  job_url text not null
);

create table if not exists application_errors (
  id uuid primary key default gen_random_uuid(),
  application_id uuid not null references applications(id) on delete cascade,
  error_message text not null,
  page_url text,
  created_at timestamptz not null default now()
);

create unique index if not exists applications_user_company_title_key
  on applications (user_id, lower(company), lower(job_title));

create index if not exists applications_user_status_idx
  on applications (user_id, status);

create index if not exists applications_user_platform_idx
  on applications (user_id, platform);
