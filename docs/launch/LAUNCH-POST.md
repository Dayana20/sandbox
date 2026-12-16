# Launch post

The text for the class Slack channel, kept here so the submission can link it. **Posted** by Dayana in the class's #general
channel on Dec 3, 2026, at 9:30 PM ET: [the message](https://nyu-cwf8604.slack.com/archives/C0C13TUUZJ5/p1796351407856339) (it carries the workspace invite, which stays out of this
public repository). The posted message listed Python 3.14 and git under what you need; since 1.2.0 the client installs
from the release with `uv` alone. It also said the review meeting is scheduled after you approve; that happens only when
the request gives a start and end time. The text below is the current version. The posted message had no recording; the recording of the key scenario, made on Dec 7, is
[s1-prepare-review-2026-12-07.mp4](../evidence/launch/s1-prepare-review-2026-12-07.mp4) and goes out as a reply to the post.

---

**Project Review Agent: your project review, prepared from your own notes, issues and meetings.** For a student or
small-team lead who prepares a weekly project review: ask *"Prepare my Friday review for ATLAS"* and the agent reads the
project's notes in your Dropbox, its open cards in your Trello list and the review meetings it scheduled in your Google
Calendar, then shows you the finished review document. **Nothing is saved until you approve that exact document**; then
it is saved to your Dropbox and checked by reading it back.

**Try it (about 15 minutes):** https://github.com/Dayana20/sandbox/blob/hw3-milestone2/docs/GETTING-STARTED.md

**What you need**

- Join our Slack workspace first; sign-in accepts only this workspace. The invite link is in the channel message, not in
  this public repository, so the workspace stays limited to the class.
- Your own Dropbox, Trello and Google accounts. Google Calendar works only for listed test users: send us your Google
  address and we add it.
- The terminal client: one install command on the getting-started page (`uv tool install ...`; it shows how to get
  `uv` if you don't have it).

**Limits**

- At most about 10 people at once; documents of 10 MiB or less.
- Trello access lasts one day; reconnect from the Connect page after that.
- Every review and readiness question reads **one Trello list you choose**; the agent or the CLI asks which one, and there is no
  skipping it on the real server. In Slack, add `--list <Trello list id>` to `/docagent readiness` and `/docagent review`
  (signed in, `https://syncflow.duckdns.org/v1/connections/trello/lists` shows each list's id).
- The agent sees only meetings it scheduled itself (the shared calendar contract cannot list a calendar), and it
  schedules a review meeting only when you give it a start and end time.
- Google Calendar access lasts seven days while our Google app is in testing; reconnect from the Connect page after that.
- Answers take about 5 to 20 seconds.

**Feedback:** open an issue at https://github.com/Dayana20/sandbox/issues with "launch-feedback" in the title (we add
the label). Security problems: message the team privately, not in an issue.
