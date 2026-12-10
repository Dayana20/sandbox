# Second interface: the same workflow from Slack and from the terminal client

The readiness workflow for the project `ATLAS`, run on production (`https://syncflow.duckdns.org`, release
`hw3-m2-1.1.0`, commit `b24857a`) by the same user through both interfaces. Both go through the same API endpoint
(`POST /v1/workflows`, scenario `review_readiness`) with the user's own Dropbox, Trello and Google Calendar connections
and the Trello list *Atlas / To Do*.

![Slack and terminal client, same result](second-interface-2026-12-08.png)

| | Slack bot | Terminal client |
| --- | --- | --- |
| When | Dec 8, 2026, 9:47 PM ET | Dec 7, 2026, about 9:08 PM ET ([recording](s1-prepare-review-2026-12-07.mp4)) |
| Request | `/docagent readiness ATLAS --list <Atlas / To Do id>` in the team workspace, answer visible only to the user | *"What is missing for my ATLAS review?"*, then the list *Atlas / To Do* when asked |
| Path | Slack, the bot, the API (fixed workflow, no model) | the CLI, the agent, the API |
| Result | Notes 1, open issues 2, meetings 0; missing: no review meeting | 1 note and 2 open issues; no review meeting, the only item missing |
| Record | workflow `wf_46f610d04cf84252827bfc875fe256ed` | run `run_794af6de863f415d733b255e7d29d4f8` |

**Same state, both ways:** the counts come from the same provider records (the note `/projects/ATLAS/notes/standup.md`
and the two open cards on *Atlas / To Do*), and neither run changed anything.

**Found while recording:** on production the Slack bot needs `--list <Trello list id>` for every readiness or review
request; without it the answer is `[error] Select a valid Trello list ID` (nothing changed). The bot's help shows the
option, but it does not ask for a list the way the agent does. The CLI's menu had the same gap and was fixed in #151.
The user's internal id on the CLI prompt is blurred.
