- This repository's tests read the job `live` of the rendered `live.yml` by its name and its
  pytest step by its command, so that a further job and a further step can stand beside them,
  while the secrets still stand in that step alone. Nothing that a source renders changes.
  (https://github.com/xippios/sdk-template/issues/374)
