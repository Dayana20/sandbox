# Changelog

Releases of the Project Review Agent, newest first. Each is a GitHub Release on this repository with the commit it was
built from. The terminal client (`documentagent`) is attached to each release from 1.2.0 on as a wheel that installs on
macOS, Linux and Windows, with `SHA256SUMS` to check the download.

## hw3-m2-1.2.0

**Security**

- With production sign-in, the Milestone 1 routes on the shared provider accounts (`/files`, `POST /workflows/meeting`)
  are no longer served: any container on the API's networks could use them without a user or an approval (#157).
- Odd input that made the Slack routes answer `500` before the signature check (non-ASCII signature or timestamp) and a
  signed body that is not a JSON object are now refused; a review date must be a real calendar date. Found by fuzzing
  (#152).
- CI runs Semgrep security rules on every pull request, and every workflow pins its actions to a commit (#154).

**Terminal client 1.2.0**

- Installs from the release: one command, no `git` and no source build (this release).
- On the real server it always asks which Trello list to read, and never offers a skip that the server refuses (#151).
- Connects to the deployed product by default; `--local` for the local stack (#147).
- "Check the services" reports the agent as up when the gateway asks for sign-in (#147).

**Web and documentation**

- Slack sign-in and each provider connection land on the Connect page with next steps, instead of JSON (#147).
- The getting-started page puts notes at the top level of Dropbox, where the product reads them (#147).
- Launch-week records: traction report, retrospective, status page, postmortems, extensions (#148, #152 to #157).

## hw3-m2-1.1.0 (Dec 7, 2026, pre-release)

- The Slack bot ships in the release image again, with `rich` pinned (#146). Deployed to production on Dec 7.

## hw3-m2-1.0.0 (Dec 3, 2026)

- The Milestone 2 release: the Project Review Agent service, Slack sign-in, each user's own Dropbox, Trello and Google
  Calendar connections, proposals saved only after the user approves them, released by image digest. Deployed to
  production on Dec 3 at 05:08 UTC.
