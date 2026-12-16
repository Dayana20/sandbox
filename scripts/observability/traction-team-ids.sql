-- Lists every account with its Slack user id, so the team can recognise its own accounts and pass their user ids to
-- traction.sql as `exclude`. Its output holds real identifiers: read it on the VM, never commit or share it.
--
--   sudo docker exec -i document-storage-db sh -c 'psql -X -U docstore_owner -d "$DOCSTORE_DB"' \
--     < scripts/observability/traction-team-ids.sql

select u.id as user_id, s.team_id, s.slack_user_id, (u.created_at at time zone 'UTC')::date as first_day
from users u
left join slack_identities s on s.user_id = u.id
order by u.created_at;
