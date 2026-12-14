kind: fixed
The test run no longer hangs silently: every test has a time limit (120 seconds by default, AGENTPLANE_TEST_TIMEOUT to change it) that fails a stuck test with its name and a stack, and the waits in tests now carry timeouts.
