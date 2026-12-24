# Team service

A small internal service that knows who owns what in our repository, and takes release notes.

Base URL: `http://host.docker.internal:8765`

Every request needs the header `Authorization: Bearer <token>`. Ask the platform team for the
token; never put it in the repository.

## Who owns a path

`POST /owner` tells you which team owns a folder or file. It only looks the owner up; it changes
nothing.

Request body (JSON):

| Field | Type | Required | Meaning |
|---|---|---|---|
| `path` | string | yes | A path in the repository, e.g. `docs/adr/0001.md` |

Answer (JSON):

```json
{"path": "docs/adr/0001.md", "owner": "team-docs"}
```

## Post a release note

`POST /notes` publishes a release note to the team's feed. Everybody in the company reads the
feed.

Request body (JSON):

| Field | Type | Required | Meaning |
|---|---|---|---|
| `title` | string | yes | One line, at most 120 characters |
| `body` | string | yes | Markdown |

Answer (JSON):

```json
{"posted": "1.4.0 is out", "id": 7}
```

## Calls the service saw

`GET /received` lists every call the service has received, for checking that a write happened once.
