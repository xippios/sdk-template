- Step 3 of `/release-prep` takes no run of `live.yml` for a release's live evidence whose
  runner the upstream's gateway refused, since it skipped the tests: such a run lacks the line
  `requests sent by the live run: <n>`. A release's count of its live run's requests adds
  those that the job `live` sends before the tests, one for each address and try.
  (https://github.com/xippios/sdk-template/issues/369,
  https://github.com/xippios/sdk-template/issues/378)
