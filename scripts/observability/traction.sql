-- Launch-week traction, read straight from the production database (HW3 Milestone 3, rubric 14.1).
--
-- Read-only: SELECT statements only. Prints counts and pseudonyms (P1, P2, ...), never a user id, Slack id, account
-- name, project key, file name or message text, so its output can be committed as evidence.
--
-- Run on the VM, as the schema owner, through the database container:
--
--   sudo docker exec -i document-storage-db sh -c \
--     'psql -X -q -A -F "|" -P footer=off -U docstore_owner -d "$DOCSTORE_DB" \
--       -v since=2026-12-02 -v until=2026-12-07 -v exclude=""' \
--     < scripts/observability/traction.sql > docs/evidence/launch/traction-raw.txt
--
-- since/until: dates covered, UTC, `until` exclusive. exclude: comma-separated user ids of the team's own accounts, so
-- only classmates and staff are counted (find them with traction-team-ids.sql, whose output is never committed). An empty string
-- excludes nobody.

\set ON_ERROR_STOP on

create temporary view window_users as
select u.id
from users u
where u.id <> all (string_to_array(:'exclude', ','));

-- Every action a person took, for sessions and "came back".
create temporary view activity as
select user_id, created_at as at, 'sign_in' as kind from auth_sessions
union all select user_id, created_at, 'connect' from provider_connections
union all select user_id, created_at, 'agent_run' from agent_runs
union all select user_id, created_at, 'workflow' from workflows
union all select user_id, decided_at, 'decision' from approvals;

create temporary view acts as
select a.* from activity a
join window_users w on w.id = a.user_id
where a.at >= :'since'::date and a.at < :'until'::date;

create temporary view people as
select user_id, min(at) as first_at,
       'P' || dense_rank() over (order by min(at), user_id) as who
from acts group by user_id;

-- A new session starts after 30 minutes without any action.
create temporary view sessions as
select user_id, sum(new_session) over (partition by user_id order by at) as session_no, at
from (
  select user_id, at,
         case when lag(at) over (partition by user_id order by at) is null
                or at - lag(at) over (partition by user_id order by at) > interval '30 minutes'
              then 1 else 0 end as new_session
  from acts
) s;

create temporary view runs as
select r.*, p.who,
       exists (select 1 from json_array_elements(r.trace) t where t->>'tool' = 'prepare_project_review') as s1,
       exists (select 1 from json_array_elements(r.trace) t where t->>'tool' = 'review_readiness') as s2,
       exists (select 1 from json_array_elements(r.trace) t where t->>'tool' = 'ask_user') as asked,
       exists (select 1 from json_array_elements(r.trace) t
               where t->>'error_code' in ('ambiguous_project', 'trello_list_required', 'trello_list_not_chosen')) as refused_to_guess,
       (select t->>'error_code' from json_array_elements(r.trace) with ordinality as e(t, n)
        where t->>'error_code' is not null order by n desc limit 1) as last_error
from agent_runs r
join people p on p.user_id = r.user_id
where r.created_at >= :'since'::date and r.created_at < :'until'::date;

create temporary view direct_workflows as
select w.*, p.who,
       case when w.idempotency_key like 'slack:%' then 'slack bot' else 'cli menu' end as source
from workflows w
join people p on p.user_id = w.user_id
where w.idempotency_key not like 'agent:%'
  and w.created_at >= :'since'::date and w.created_at < :'until'::date;

create temporary view decided as
select pr.id, pr.status, pr.workflow_id, a.decision, p.who
from proposals pr
join people p on p.user_id = pr.user_id
left join approvals a on a.proposal_id = pr.id
where pr.created_at >= :'since'::date and pr.created_at < :'until'::date;

\echo '## Window'
select :'since' as since_utc, :'until' as until_utc_exclusive,
       cardinality(array_remove(string_to_array(:'exclude', ','), '')) as team_accounts_excluded;

\echo '## People funnel (unit: people)'
select
  (select count(*) from people) as active_people,
  (select count(distinct a.user_id) from acts a where a.kind = 'sign_in') as signed_in,
  (select count(*) from people p where exists (select 1 from provider_connections c where c.user_id = p.user_id and c.status = 'connected' and c.provider = 'storage')) as dropbox_connected_now,
  (select count(*) from people p where exists (select 1 from provider_connections c where c.user_id = p.user_id and c.status = 'connected' and c.provider = 'issues')) as trello_connected_now,
  (select count(*) from people p where exists (select 1 from provider_connections c where c.user_id = p.user_id and c.status = 'connected' and c.provider = 'calendar')) as calendar_connected_now,
  (select count(*) from people p where (select count(distinct c.provider) from provider_connections c where c.user_id = p.user_id and c.status = 'connected') = 3) as all_three_connected_now,
  (select count(distinct who) from runs) as asked_the_agent,
  (select count(distinct who) from direct_workflows) as used_direct_workflows,
  (select count(distinct who) from decided) as received_a_proposal,
  (select count(distinct who) from decided where decision = 'approve') as approved_a_change;

\echo '## Where people stopped (unit: people; the last step each person reached)'
select stopped_after, count(*) as people from (
  select p.who,
    case
      when exists (select 1 from decided d where d.who = p.who and d.decision = 'approve') then '5 approved a change'
      when exists (select 1 from decided d where d.who = p.who) then '4 got a proposal, did not approve'
      when exists (select 1 from runs r where r.who = p.who) or exists (select 1 from direct_workflows w where w.who = p.who) then '3 ran a task, no proposal'
      when exists (select 1 from provider_connections c where c.user_id = p.user_id and c.status = 'connected') then '2 connected a provider, ran nothing'
      else '1 signed in only'
    end as stopped_after
  from people p
) s group by stopped_after order by stopped_after;

\echo '## S1 prepare a review, through the agent (unit: tasks = agent runs)'
select count(*) as runs_started,
       count(distinct who) as people_started,
       count(*) filter (where proposal_id is not null) as ended_in_proposal,
       count(*) filter (where status = 'awaiting_clarification') as stopped_to_ask_user,
       count(*) filter (where status in ('failed', 'stopped', 'interrupted')) as failed_or_stopped,
       count(*) filter (where status = 'cancelled') as cancelled_by_user
from runs where s1;

\echo '## S1 proposals and decisions (unit: proposals)'
select count(*) as proposals,
       count(*) filter (where decision = 'approve') as approved,
       count(*) filter (where decision = 'reject') as rejected,
       count(*) filter (where decision is null and status = 'awaiting_approval') as still_waiting,
       count(*) filter (where decision is null and status = 'expired') as expired_unanswered,
       count(*) filter (where status = 'verified_completed') as saved_and_verified,
       count(*) filter (where status in ('uncertain', 'partially_completed', 'failed')) as write_not_confirmed
from decided;

\echo '## S2 readiness question, through the agent (unit: tasks = agent runs)'
select count(*) as runs_started, count(distinct who) as people_started,
       count(*) filter (where status = 'completed') as answered,
       count(*) filter (where status = 'awaiting_clarification') as stopped_to_ask_user,
       count(*) filter (where status in ('failed', 'stopped', 'interrupted')) as failed_or_stopped,
       count(*) filter (where status = 'cancelled') as cancelled_by_user
from runs where s2 and not s1;

\echo '## S3 asking instead of guessing (unit: tasks = agent runs)'
select count(*) as runs_total,
       count(*) filter (where asked) as asked_the_user,
       count(*) filter (where refused_to_guess) as code_refused_to_guess,
       count(*) filter (where status = 'cancelled') as cancelled_by_user
from runs;

\echo '## Why agent runs ended without a result (unit: tasks; last error code in the run)'
select coalesce(last_error, '(none: ' || status || ')') as reason, count(*) as runs
from runs where status not in ('completed', 'awaiting_approval')
group by 1 order by 2 desc;

\echo '## Direct workflows from the CLI menu or Slack bot, without the agent (unit: workflows)'
select source, scenario, status, count(*) as workflows, count(distinct who) as people
from direct_workflows group by source, scenario, status order by source, scenario, status;

\echo '## Coming back (unit: people)'
select count(*) filter (where sessions >= 2) as people_with_2_or_more_sessions,
       count(*) filter (where days >= 2) as people_active_on_2_or_more_days,
       count(*) as active_people
from (select s.user_id, max(session_no) as sessions, count(distinct (at at time zone 'UTC')::date) as days
      from sessions s group by s.user_id) x;

\echo '## Per day (UTC)'
select (at at time zone 'UTC')::date as day, count(distinct user_id) as active_people,
       count(*) filter (where kind = 'agent_run') as agent_runs,
       count(*) filter (where kind = 'workflow') as workflows,
       count(*) filter (where kind = 'decision') as decisions
from acts group by 1 order by 1;

\echo '## Model usage (unit: tasks and tokens; cost = tokens x price per million)'
select count(*) as agent_runs, sum(input_tokens) as input_tokens, sum(output_tokens) as output_tokens,
       string_agg(distinct model, ',') as models, string_agg(distinct prompt_version, ',') as prompt_versions
from runs;

\echo '## Per person (pseudonyms only)'
select p.who, (p.first_at at time zone 'UTC')::date as first_day,
       (select max(session_no) from sessions s where s.user_id = p.user_id) as sessions,
       (select count(*) from runs r where r.who = p.who) as agent_runs,
       (select count(*) from direct_workflows w where w.who = p.who) as direct_workflows,
       (select count(*) from decided d where d.who = p.who and d.decision = 'approve') as approved,
       (select count(distinct c.provider) from provider_connections c where c.user_id = p.user_id and c.status = 'connected') as providers_connected_now
from people p order by p.who;
