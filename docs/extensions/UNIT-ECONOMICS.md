# Unit economics (extension: Product learning and Demo Day)

What it costs to serve one active user of the Project Review Agent for a month, from the launch-week data, compared with
what a user might pay. Written Dec 8, 2026. Owner: Annie.

**Scope and limits.** An *active user* is a signed-in person who runs at least one agent task in the month. No external
user signed in during launch week ([TRACTION.md](../launch/TRACTION.md)), so the cost per task below is measured on the
team's own production runs, and the number of tasks per user is an assumption, stated with its range. All prices are in
USD and exclude tax.

## 1. Cost per agent task (measured)

| Source | Agent runs | Input tokens | Output tokens | Model cost | Per run |
| --- | --- | --- | --- | --- | --- |
| Production, team runs, Dec 3 to 8 ([internal-sensitivity](../evidence/launch/internal-sensitivity/sensitivity-through-dec8-team-included.txt)) | 9 | 61,393 | 1,518 | $0.0069 | **$0.00077** |
| Pre-launch evaluation, Dec 2 ([evals](../evals/README.md#results)) | 35 | 119,367 | 2,976 | $0.013 | $0.00037 |

Prices: `gpt-6-luna` at $0.10 per million input and $0.50 per million output tokens (price page, Dec 1, 2026;
[COST.md](../COST.md)). In production a run averaged about 6,800 input and 170 output tokens, so **input tokens are 89%
of the model cost**. A production run used about twice the input of an evaluation run (about 3,400). The likely reason:
8 of 9 production runs stopped to ask which project or Trello list to use, and each answer adds two model calls
([LAUNCH-READINESS.md, section 2](../LAUNCH-READINESS.md#2-capacity-estimate-across-the-request-path-rubric-102)).

The database, the Dropbox, Trello and Google Calendar calls and the Slack sign-in add no per-task charge: the database
runs on the same VM, and providers are reached with each user's own account.

## 2. Fixed monthly cost

| Item | Today | If the free allowance were not available | Source |
| --- | --- | --- | --- |
| Production VM (API, agent, PostgreSQL, gateway) | $0: one `VM.Standard.E2.1.Micro`, Always Free | $27.01: E4 flex, 1 OCPU and 8 GB, 730 hours | [infrastructure audit, section 9](../HW3-M2-INFRASTRUCTURE-AUDIT.md#9-cost-inventory) |
| 50 GB boot volume (includes the database and backups) | $0 within 200 GB free | $2.13 at $0.0425 per GB-month | same |
| Domain, certificate, CI, image registry | $0 | $0 | [COST.md](../COST.md) |
| **Total** | **$0** | **$29.14** | |

Oracle's Always Free tier includes two `VM.Standard.E2.1.Micro` instances (1 GB of memory each) and 200 GB of block
volume storage, and may reclaim an idle instance ([Oracle, Always Free resources](https://docs.oracle.com/iaas/Content/FreeTier/resourceref.htm)).

## 3. Cost per active user per month

Assumption: a user prepares one review a week and asks two readiness questions, so **3 tasks a week, about 13 a month**.
The range uses launch week's 4.5 runs per active account (9 runs, 2 accounts), about 19.5 a month.

| Active users | Model, 13 tasks | Model, 19.5 tasks | Hosting today | Hosting on a paid VM | **Total today** | **Total, paid VM** |
| --- | --- | --- | --- | --- | --- | --- |
| 10 | $0.010 | $0.015 | $0 | $2.91 | **$0.01** | **$2.92 to $2.93** |
| 50 | $0.010 | $0.015 | $0 | $0.58 | **$0.01** | **$0.59 to $0.60** |
| 100 | $0.010 | $0.015 | $0 | $0.29 | **$0.01** | **$0.30 to $0.31** |

The VM was tested at the launch restriction of 10 *simultaneous* users ([LAUNCH-READINESS.md, section
5](../LAUNCH-READINESS.md#5-launch-decision-rubric-107)). 50 or 100 active users a month at 3 tasks a week is far fewer
simultaneous runs than that, but the 1 GB VM has not been measured beyond it.

## 4. Compared with what a user might pay

A reference point: Trello's Standard plan is $5 per user a month billed annually, $6 billed monthly
([Trello pricing](https://trello.com/pricing)). If a user paid the same $5 a month for the review agent:

- on today's free hosting, the cost is about $0.01, so nearly all of the $5 is margin;
- on a paid VM, the cost is $2.92 at 10 users (58% of the price) and $0.30 at 100 users (6%).

The product covers its cost from about 6 paying users on a paid VM ($29.14 / $5), before payment fees and support.

## 5. The design decision that most affects the cost

**Running the API, the agent and PostgreSQL together on one small always-on VM.** It makes hosting free today, and
without the free tier hosting is 95% or more of the cost per user in every row of section 3; the model costs about a cent
per user a month. The cost per user therefore depends almost only on how many users share the VM, not on how much
they use the agent.

Among the per-task costs, the largest lever is the input sent to the model on each call: the prompt and up to 6,000
characters per tool result are sent again on every model call, and each clarifying question adds two calls. Checking the
project and Trello list in code instead of in extra model turns, and the 30,000-token cap per run
(`services/agent/loop.py`), keep a task under about $0.001.

## 6. What this does and does not show

- **Shows:** the model is not the cost driver at this product's usage, and the fixed hosting cost sets the price floor.
- **Does not show:** real usage per user (no external users in launch week); the cost of support, payment fees or a paid
  Dropbox, Trello or Google account; or whether the 1 GB VM serves more than 10 simultaneous users.
- **Measured by the team:** tokens, runs and prices above. **Supplied by providers:** the model price, Oracle's free
  allowance and list prices, and Trello's plan price.
