-- What psql says each random task holds, worked out a different way from prime
-- and written the way planner_main prints it. Run by gen.sh.
set timezone = 'UTC';
\set clock '''YYYY-MM-DD"T"HH24:MI:SS.US"Z"'''
select code,
  coalesce(parent::text, '~'),
  coalesce(trunc(extract(epoch from due) * 1000000)::text || ' ' || to_char(due, :clock)
    || case when due < '0001-01-01 00:00Z' then ' BC' else '' end, '~'),
  trunc(extract(epoch from made) * 1000000)::text || ' ' || to_char(made, :clock)
    || case when made < '0001-01-01 00:00Z' then ' BC' else '' end,
  coalesce('[' || note || ']', '~'),
  coalesce(done::int::text, '~'),
  coalesce(effort::text, '~')
from tasks order by code;
