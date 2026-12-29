- This repository's own `.secrets.baseline` drops its one entry, which matched no line of
  `copier.yml` any more, so `pre-commit run --all-files` passes here again instead of
  writing the file anew and failing. Nothing that a source renders changes.
  (https://github.com/xippios/sdk-template/issues/383)
