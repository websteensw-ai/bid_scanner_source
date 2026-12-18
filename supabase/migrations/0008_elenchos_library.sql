-- =========================================================
-- 출제 파이프라인 1단계: 원천 서고(FR-1·2), 사용 이력(FR-4), 확정 번역어(FR-2), 감사 기록(NF-7)
-- 학습 기록과 같은 방식: 테이블은 API 로 노출하지 않고, 서버 키를 확인하는 함수로만 읽고 쓴다.
-- 학생 API 로는 어떤 경우에도 나가지 않는다(NF-2) — 웹 경로는 교육설계자 권한만.
-- 검색 색인: 문단을 낱말 안 바이그램 문자열(서버가 만듦)로 바꾼 tsvector('simple').
-- =========================================================
create table if not exists elenchos.lib_sources (
  id         text primary key,
  data       jsonb not null,
  updated_at timestamptz not null default now()
);
create table if not exists elenchos.lib_paragraphs (
  source_id text not null references elenchos.lib_sources(id) on delete cascade,
  seq       int  not null,
  text      text not null,
  anchor    text not null default '',
  line_ref  text not null default '',
  draft     text not null default '',
  final     text not null default '',
  grams     tsvector,
  primary key (source_id, seq)
);
create index if not exists lib_paragraphs_grams on elenchos.lib_paragraphs using gin (grams);
create table if not exists elenchos.lib_usage (
  id   bigserial primary key,
  data jsonb not null,
  at   timestamptz not null default now()
);
create table if not exists elenchos.lib_terms (
  src  text primary key,
  ko   text not null,
  note text not null default ''
);
create table if not exists elenchos.lib_audit (
  id     bigserial primary key,
  at     timestamptz not null default now(),
  who    text not null,
  action text not null,
  target text not null default '',
  detail jsonb not null default '{}'::jsonb
);
create table if not exists elenchos.lib_links (
  session_id text not null,
  label      text not null,
  source_id  text not null,
  primary key (session_id, label)
);
alter table elenchos.lib_links enable row level security;
alter table elenchos.lib_sources enable row level security;
alter table elenchos.lib_paragraphs enable row level security;
alter table elenchos.lib_usage enable row level security;
alter table elenchos.lib_terms enable row level security;
alter table elenchos.lib_audit enable row level security;

create or replace function public.elenchos_lib_put_source(p_key text, p_id text, p_data jsonb, p_rows jsonb)
returns void language plpgsql security definer set search_path = '' as $$
begin
  perform elenchos.check_key(p_key);
  insert into elenchos.lib_sources (id, data, updated_at) values (p_id, p_data, now())
  on conflict (id) do update set data = excluded.data, updated_at = now();
  if p_rows is not null then
    delete from elenchos.lib_paragraphs where source_id = p_id;
    insert into elenchos.lib_paragraphs (source_id, seq, text, anchor, line_ref, draft, final, grams)
    select p_id, (r->>'seq')::int, r->>'text', coalesce(r->>'anchor', ''), coalesce(r->>'line_ref', ''),
           coalesce(r->>'draft', ''), coalesce(r->>'final', ''), to_tsvector('simple', coalesce(r->>'grams', ''))
    from jsonb_array_elements(p_rows) r;
  end if;
end $$;

create or replace function public.elenchos_lib_get_source(p_key text, p_id text) returns jsonb
language plpgsql security definer set search_path = '' as $$
begin
  perform elenchos.check_key(p_key);
  return (select data from elenchos.lib_sources where id = p_id);
end $$;

create or replace function public.elenchos_lib_list_sources(p_key text) returns jsonb
language plpgsql security definer set search_path = '' as $$
begin
  perform elenchos.check_key(p_key);
  return coalesce((select jsonb_agg(data order by id) from elenchos.lib_sources), '[]'::jsonb);
end $$;

create or replace function public.elenchos_lib_delete_source(p_key text, p_id text) returns void
language plpgsql security definer set search_path = '' as $$
begin
  perform elenchos.check_key(p_key);
  delete from elenchos.lib_sources where id = p_id;
end $$;

create or replace function public.elenchos_lib_paragraphs(p_key text, p_id text, p_from int, p_to int) returns jsonb
language plpgsql security definer set search_path = '' as $$
begin
  perform elenchos.check_key(p_key);
  return coalesce((select jsonb_agg(jsonb_build_object('source_id', source_id, 'seq', seq, 'text', text,
                     'anchor', anchor, 'line_ref', line_ref, 'draft', draft, 'final', final) order by seq)
                   from elenchos.lib_paragraphs where source_id = p_id and seq between p_from and p_to), '[]'::jsonb);
end $$;

create or replace function public.elenchos_lib_set_translation(p_key text, p_id text, p_seq int, p_draft text,
                                                               p_final text) returns void
language plpgsql security definer set search_path = '' as $$
begin
  perform elenchos.check_key(p_key);
  update elenchos.lib_paragraphs set draft = coalesce(p_draft, ''), final = coalesce(p_final, '')
  where source_id = p_id and seq = p_seq;
end $$;

-- 후보 문단: 같은 서고 판이면 같은 결과(NF-8) — 점수 같으면 원천 ID·문단 번호 순
create or replace function public.elenchos_lib_search(p_key text, p_query text, p_limit int) returns jsonb
language plpgsql security definer set search_path = '' as $$
declare q tsquery;
begin
  perform elenchos.check_key(p_key);
  q := to_tsquery('simple', p_query);
  return coalesce((select jsonb_agg(x.j) from (
      select jsonb_build_object('source_id', source_id, 'seq', seq, 'text', text, 'anchor', anchor,
                                'line_ref', line_ref) as j
      from elenchos.lib_paragraphs where grams @@ q
      order by ts_rank_cd(grams, q) desc, source_id, seq
      limit greatest(1, least(coalesce(p_limit, 300), 1000))) x), '[]'::jsonb);
end $$;

create or replace function public.elenchos_lib_df(p_key text, p_queries text[]) returns jsonb
language plpgsql security definer set search_path = '' as $$
declare out jsonb := '{}'::jsonb; q text;
begin
  perform elenchos.check_key(p_key);
  foreach q in array coalesce(p_queries, array[]::text[]) loop
    out := out || jsonb_build_object(q, (select count(*) from elenchos.lib_paragraphs
                                         where grams @@ to_tsquery('simple', q)));
  end loop;
  return out || jsonb_build_object('_total', (select count(*) from elenchos.lib_paragraphs));
end $$;

create or replace function public.elenchos_lib_add_usage(p_key text, p_data jsonb) returns void
language plpgsql security definer set search_path = '' as $$
begin
  perform elenchos.check_key(p_key);
  insert into elenchos.lib_usage (data) values (p_data);
end $$;

create or replace function public.elenchos_lib_list_usage(p_key text) returns jsonb
language plpgsql security definer set search_path = '' as $$
begin
  perform elenchos.check_key(p_key);
  return coalesce((select jsonb_agg(data order by id) from elenchos.lib_usage), '[]'::jsonb);
end $$;

create or replace function public.elenchos_lib_put_term(p_key text, p_src text, p_ko text, p_note text) returns void
language plpgsql security definer set search_path = '' as $$
begin
  perform elenchos.check_key(p_key);
  insert into elenchos.lib_terms (src, ko, note) values (p_src, p_ko, coalesce(p_note, ''))
  on conflict (src) do update set ko = excluded.ko, note = excluded.note;
end $$;

create or replace function public.elenchos_lib_list_terms(p_key text) returns jsonb
language plpgsql security definer set search_path = '' as $$
begin
  perform elenchos.check_key(p_key);
  return coalesce((select jsonb_agg(jsonb_build_object('src', src, 'ko', ko, 'note', note) order by src)
                   from elenchos.lib_terms), '[]'::jsonb);
end $$;

create or replace function public.elenchos_lib_audit(p_key text, p_who text, p_action text, p_target text,
                                                     p_detail jsonb) returns void
language plpgsql security definer set search_path = '' as $$
begin
  perform elenchos.check_key(p_key);
  insert into elenchos.lib_audit (who, action, target, detail)
  values (p_who, p_action, coalesce(p_target, ''), coalesce(p_detail, '{}'::jsonb));
end $$;

create or replace function public.elenchos_lib_list_audit(p_key text, p_limit int) returns jsonb
language plpgsql security definer set search_path = '' as $$
begin
  perform elenchos.check_key(p_key);
  return coalesce((select jsonb_agg(jsonb_build_object('at', at, 'who', who, 'action', action, 'target', target,
                                                       'detail', detail) order by id desc)
                   from (select * from elenchos.lib_audit order by id desc
                         limit greatest(1, least(coalesce(p_limit, 100), 500))) a), '[]'::jsonb);
end $$;

create or replace function public.elenchos_lib_set_link(p_key text, p_session text, p_label text, p_source text)
returns void language plpgsql security definer set search_path = '' as $$
begin
  perform elenchos.check_key(p_key);
  if coalesce(p_source, '') = '' then
    delete from elenchos.lib_links where session_id = p_session and label = p_label;
  else
    insert into elenchos.lib_links (session_id, label, source_id) values (p_session, p_label, p_source)
    on conflict (session_id, label) do update set source_id = excluded.source_id;
  end if;
end $$;

create or replace function public.elenchos_lib_links(p_key text, p_session text) returns jsonb
language plpgsql security definer set search_path = '' as $$
begin
  perform elenchos.check_key(p_key);
  return coalesce((select jsonb_object_agg(label, source_id) from elenchos.lib_links
                   where session_id = p_session), '{}'::jsonb);
end $$;

do $$
declare f text;
begin
  foreach f in array array[
    'elenchos_lib_put_source(text, text, jsonb, jsonb)', 'elenchos_lib_get_source(text, text)',
    'elenchos_lib_list_sources(text)', 'elenchos_lib_delete_source(text, text)',
    'elenchos_lib_paragraphs(text, text, int, int)', 'elenchos_lib_set_translation(text, text, int, text, text)',
    'elenchos_lib_search(text, text, int)', 'elenchos_lib_df(text, text[])',
    'elenchos_lib_add_usage(text, jsonb)', 'elenchos_lib_list_usage(text)',
    'elenchos_lib_put_term(text, text, text, text)', 'elenchos_lib_list_terms(text)',
    'elenchos_lib_audit(text, text, text, text, jsonb)', 'elenchos_lib_list_audit(text, int)',
    'elenchos_lib_set_link(text, text, text, text)', 'elenchos_lib_links(text, text)']
  loop
    execute format('revoke all on function public.%s from public, authenticated', f);
    execute format('grant execute on function public.%s to anon', f);
  end loop;
end $$;
