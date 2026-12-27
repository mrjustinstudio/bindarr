# Security

## Reporting a problem

Please report security problems privately, by email to **hello@mrjustin.studio**, not in a public
issue. Say what you found, which version (it's at the bottom of the sidebar, or in `docker logs`),
and how to see it happen. You'll get a reply within a week; once it's fixed, the CHANGELOG says so,
with thanks if you want them.

## Versions that get fixes

Bindarr is a beta (0.x). Fixes go into the newest release only, so please update before
reporting: `docker compose pull`, then `docker compose up -d`.

## What counts

Anything that lets someone:

- use Bindarr or its API without signing in or without the API key;
- read the keys and passwords stored in Bindarr (Prowlarr, download clients, metadata services,
  notification channels, reading lists, the API key itself);
- run scripts in Bindarr's pages, for example through a book's title or description;
- make Bindarr write files outside its data and library folders;
- reach other machines through Bindarr in ways its settings don't intend.

Not in scope: problems in Prowlarr, download clients or other apps themselves (report those to
them), a Bindarr with sign-in turned off on purpose, and the known limits in the README.
