# Document a folder

This workflow documents one folder of a repository: a linter looks at the folder first, a writer
reads it and writes its documentation, and a person approves before anything is published.

## What you change each time

- **The folder to document.** Usually `src`, but a team often points it at a single package.
- **How the writer should write.** By default it documents the folder for a new joiner; some teams
  ask for a shorter reference instead.

## What stays the same

The linter runs before the writer, and nothing is published without the approval.
