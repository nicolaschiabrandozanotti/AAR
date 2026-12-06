# Project rules

This project follows spec-driven development.

- Implement features strictly according to the APPROVED spec in `specs/<id>/spec.md`. Do not add behaviour the spec does not list.
- Respect the spec's constraints and scope limits. Do not touch files outside the allowed scope.
- Every requirement needs at least one test. The test name or its docstring must reference the requirement id (e.g. `REQ-1`).
- When a task from `specs/<id>/tasks.md` is done, mark it `[x]`. Do not edit anything else in the specs.
- Python standard library only. No new dependencies.
- Do not commit or push; leave the changes in the working tree.
- Run the tests with `python3 -m unittest discover -s tests -t .`.
