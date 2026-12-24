kind: added
Reassigning a task to a new owner now records the previous owner's folder, branch, last commit, and uncommitted files without moving or deleting the old folder. `agentplane handover` displays them and the new owner's `next:` line points to them. A later reassignment that only changes the reviewer or tester keeps that pointer.
