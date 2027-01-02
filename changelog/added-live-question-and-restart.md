- `live.yml` asks once before the live tests whether the upstream admits the runner that then
  runs them, without a credential and under the family's `User-Agent` (conventions §6), at
  the package's own `BASE_URL` and at that of each package it depends on, read from the
  code, so a source fills nothing in. Where a 403 with `text/html` shows that the
  upstream's gateway refuses the runner, the job `live` asks nothing more, skips its pytest
  step and ends without a failure, and a second job, `restart`, which alone holds
  `actions: write` and is handed no secret, starts the workflow again on a new runner, or
  ends red after the third refusal in a row. Any other answer, or none, lets the tests run
  as before. (https://github.com/xippios/sdk-template/issues/369,
  https://github.com/xippios/sdk-template/issues/378,
  https://github.com/xippios/sdk-template/issues/386)
  - Hand-apply: `README.md` — in the paragraph of `live.yml` under `## Workflows`, add the
    sentences on the question and on the job `restart`, its `GH_TOKEN` among them, as a
    render of this release has them — the update never writes a source's `README.md`, and the
    paragraph names each variable that a step takes from a secret or the job's token.
    `CLAUDE.md` — in the paragraph of `live.yml` under `## Commands`, add the two sentences on
    a run whose runner the gateway refuses, as a render of this release has them — the update
    never writes a source's `CLAUDE.md`, and such a run skips the tests and may end green.
