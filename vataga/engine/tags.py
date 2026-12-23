"""The tags a node of a scheme may carry and the reader that uses each; a tag not listed is a validator warning (`scheme_check`)."""

TAGS = {"target_journal": "works_on.journalled_target, branches.branch_of/base_of/n_of", "publishes": "run.expected_remote, run.pushed_commit", "head_made": "run.target_head",
        "delivers": "report.week, epics.delivering, run.epic_members, facts passed_any/…", "final": "facts reached('final'), epics.finished",
        "rules_check": "run.open_resolution",
        "pr_summary": "pr_body.summary_of", "pr_checks": "pr_body.checks_of", "pr_review": "pr_body.review_of", "code_host": "inbox.last_output",
        "takes": "report.period", "closes": "daemon.member_settled, daemon.journal_class", "retries": "daemon.settle (a failed run is tried again)",
        "releases": "interpret.decide (the step runs as soon as it is reached: no interrupt and no stale `per` comes before it)"}
