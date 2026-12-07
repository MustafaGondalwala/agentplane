"""Use cases: bus, tickets, talk, workflow and the rest of the control plane (K3).

Services take an explicit state directory and a clock. They open transactions through
``storage.db`` and call repository functions. They never run SQL and never import
``api``, ``mcp``, ``cli``, ``scheduler`` or ``runtimes``.
"""
