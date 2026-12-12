"""Owner proposals from role, tier, load, and listener health."""

from __future__ import annotations

from agentplane.domain.assignment import Candidate, propose_owner


def _person(
    agent_id: str,
    *,
    role: str = "coding",
    tier: str = "worker",
    listener: str = "up",
    load: int = 0,
) -> Candidate:
    return Candidate(
        agent_id=agent_id,
        role=role,
        tier=tier,
        listener=listener,
        load=load,
    )


def test_healthy_module_lead_is_proposed() -> None:
    proposal = propose_owner(
        module_lead="alpha-lead",
        module_role="coding",
        candidates=(_person("alpha-lead", tier="lead"), _person("other", load=0)),
    )
    assert proposal.owner == "alpha-lead"
    assert proposal.reason == "module lead"


def test_a_down_listener_is_skipped() -> None:
    proposal = propose_owner(
        module_lead="alpha-lead",
        module_role="coding",
        candidates=(
            _person("alpha-lead", tier="lead", listener="down"),
            _person("other", load=3),
        ),
    )
    assert proposal.owner == "other"
    assert proposal.reason == "least loaded matching role"


def test_a_hung_listener_is_skipped() -> None:
    proposal = propose_owner(
        module_lead="alpha-lead",
        module_role="coding",
        candidates=(
            _person("alpha-lead", tier="lead", listener="hung", load=0),
            _person("busy", load=4),
            _person("free", load=1),
        ),
    )
    assert proposal.owner == "free"
    assert proposal.reason == "least loaded matching role"


def test_least_loaded_role_match_wins() -> None:
    proposal = propose_owner(
        module_lead="",
        module_role="coding",
        candidates=(
            _person("busy", load=4),
            _person("free", load=1),
            _person("qa-1", role="qa", tier="qa", load=0),
        ),
    )
    assert proposal.owner == "free"


def test_no_candidate_leaves_the_owner_unset() -> None:
    proposal = propose_owner(module_lead="alpha-lead", module_role="coding", candidates=())
    assert proposal.owner is None
    assert proposal.reason == "no eligible agent"
