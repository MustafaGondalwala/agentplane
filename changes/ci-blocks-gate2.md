kind: changed
Gate 2 now blocks approval when a linked pull request has pending or unknown CI unless `ci.enabled` is set to `false`. `task link-pr` reads CI status with `gh` when `--ci` is omitted and `gh` is available.
