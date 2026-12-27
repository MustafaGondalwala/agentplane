kind: fixed
Merging and sending work back keep finished work in three rare cases: a host squash or rebase merge after Update branch is recorded, sending back a recorded merge is refused while the remote cannot be read, and a revert branch already on the remote is never overwritten.
