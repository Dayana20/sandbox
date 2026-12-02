"""Terminal client for the Project Review Agent.

The CLI talks only to the team's HTTP services: the execution API (Shini)
and the agent service (Annie). It never calls Dropbox, the calendar, the
issue tracker or the database directly, never holds provider tokens, and
holds no product rules: approvals are shown here but enforced by the API.
"""

__version__ = "0.2.0"
