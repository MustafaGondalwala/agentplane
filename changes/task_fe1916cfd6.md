kind: fixed
Unsaved work is counted in two cases that read as clean before: it sits in a folder or file that git may not open, or it was set aside with git stash on the branch of the folder. A stash in the shared project folder is left to you: no agent is told to take it.
