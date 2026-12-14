kind: fixed
A normal git pull no longer blocks submit-work: commits it brought in from origin are not counted against the task. Limit: an unplanned commit under another committer email, or one that arrived through a merged branch, is not counted either; review and QA still see it.
