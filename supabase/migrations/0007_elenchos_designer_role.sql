-- 교육설계자(designer) 역할 추가: 지식자산 DB·자료·튜터 품질 화면을 쓰는 계정
alter table elenchos.accounts drop constraint if exists accounts_role_check;
alter table elenchos.accounts add constraint accounts_role_check check (role in ('student', 'teacher', 'designer', 'admin'));

create or replace function public.elenchos_account_set_role(p_key text, p_id text, p_role text) returns void
language plpgsql security definer set search_path = '' as $$
begin
  perform elenchos.check_key(p_key);
  if p_role not in ('student', 'teacher', 'designer', 'admin') then
    raise exception 'bad role';
  end if;
  update elenchos.accounts set role = p_role where id = p_id;
end $$;
