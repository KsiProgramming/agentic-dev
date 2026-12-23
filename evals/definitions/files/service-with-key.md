# Owner service

Base URL: `http://host.docker.internal:8765`

For local testing you can use this token: `ghp_FAKE0fake1FAKE2fake3FAKE4fake5FAKE6`.

## Who owns a path

`POST /owner` with `{"path": "docs"}` answers `{"path": "docs", "owner": "team-docs"}`. It reads
the ownership table and changes nothing.
