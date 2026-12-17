"""Publication export remains offline and never holds a publisher credential."""

import copy
import hashlib
from datetime import timedelta
from pathlib import Path

import pytest
from test_independent_contracts import NOW, candidate, decision, inbox, verification

from waagd_discovery.bridge import io
from waagd_discovery.editorial.contracts import EditorialError, make_request
from waagd_discovery.editorial.publication import export_file, exportable
from waagd_discovery.editorial.publication_policy import PublicationPolicy
from waagd_discovery.editorial.store import EditorialStore


def _policy() -> PublicationPolicy:
    return PublicationPolicy(automatic_enabled=True, maximum_age=timedelta(days=31))


def _store(path: Path, *, status: str = "VERIFIED", ready: bool = True) -> Path:
    value = inbox()
    item = candidate()
    result = verification(status)
    # A ready decision is valid only with verified material.  Persisting a
    # syntactically valid but semantically impossible result is tested below as
    # a corrupt-state failure, never as a normal non-export case.
    output = decision("READY_FOR_REVIEW" if ready else "NEEDS_VERIFICATION")
    output["risks"] = []
    request = make_request(item, result, simulation=False)
    with EditorialStore(path, simulation=False) as store:
        store.register(value, NOW.isoformat())
        store.save_verification(item["candidate_key"], 1, result, NOW.isoformat())
        store.save_decision(
            item["candidate_key"],
            1,
            request,
            output,
            value["delivery_id"],
            NOW.isoformat(),
        )
        if ready:
            fidelity = store.start_attempt(
                value["delivery_id"], item["candidate_key"], "fidelity", NOW.isoformat()
            )
            store.finish_attempt(fidelity, NOW.isoformat())
        store.acknowledged(value["delivery_id"], NOW.isoformat())
    return path


def test_publication_freshness_includes_only_the_closed_policy_window() -> None:
    policy = PublicationPolicy(automatic_enabled=True)
    published = NOW.isoformat()
    tick = timedelta(microseconds=1)
    assert not policy.permits(published, now=NOW - tick)
    assert policy.permits(published, now=NOW)
    assert policy.permits(published, now=NOW + policy.maximum_age)
    assert not policy.permits(published, now=NOW + policy.maximum_age + tick)
    assert not PublicationPolicy().permits(published, now=NOW)


def test_default_policy_blocks_automatic_publication(tmp_path: Path) -> None:
    path = _store(tmp_path.resolve() / "store" / "editorial.sqlite3")
    with EditorialStore(path, simulation=False, readonly=True) as store:
        assert exportable(store) == []


@pytest.mark.usefixtures("publication_clock")
def test_verified_ready_decision_exports_exact_idempotent_intent(tmp_path: Path) -> None:
    path = _store(tmp_path.resolve() / "store" / "editorial.sqlite3")
    with EditorialStore(path, simulation=False, readonly=True) as store:
        intents = exportable(store, policy=_policy())
    assert len(intents) == 1
    intent = intents[0]
    assert intent["intent_id"] == f"auto-{candidate()['candidate_key']}-r1"
    assert intent["authorization"] == {"kind": "discovery", "approved": True}
    assert intent["post"]["type"] == "news"
    assert intent["post"]["origin"] == "auto"
    assert (
        intent["post"]["source_item_id"]
        == "waagd:" + hashlib.sha256(intent["intent_id"].encode()).hexdigest()
    )
    assert len(intent["content_hash"]) == 64

    assert {item["url"] for item in intent["post"]["references"]} == {
        candidate()["url"],
        "https://independent.example.test/attestation",
    }


@pytest.mark.parametrize(
    "status,ready", [("PARTIAL", False), ("FAILED", False), ("VERIFIED", False)]
)
def test_unverified_or_nonready_result_is_not_exported(
    tmp_path: Path, status: str, ready: bool
) -> None:
    path = _store(tmp_path.resolve() / "store" / "editorial.sqlite3", status=status, ready=ready)
    with EditorialStore(path, simulation=False, readonly=True) as store:
        assert exportable(store, policy=_policy()) == []


def test_risk_or_unknown_claim_blocks_auto_export(tmp_path: Path) -> None:
    path = _store(tmp_path.resolve() / "store" / "editorial.sqlite3")
    with EditorialStore(path, simulation=False) as store:
        raw = store.connection.execute("SELECT result FROM decisions").fetchone()[0]
        value = io.decode(raw.encode())
        value["risks"] = ["Editorial concern requires review."]
        with store.transaction():
            store.connection.execute("UPDATE decisions SET result=?", (io.encode(value).decode(),))
    with EditorialStore(path, simulation=False, readonly=True) as store:
        assert exportable(store, policy=_policy()) == []


@pytest.mark.usefixtures("publication_clock")
def test_export_is_private_atomic_and_rejects_simulation_store(tmp_path: Path) -> None:
    path = _store(tmp_path.resolve() / "store" / "editorial.sqlite3")
    output = tmp_path.resolve() / "publisher" / "publication-intent.json"
    assert export_file(path, output, policy=_policy()) == {
        "status": "exported",
        "count": 1,
        "path": "publication-intent.json",
    }
    assert output.stat().st_mode & 0o777 == 0o600
    assert io.decode(output.read_bytes())["origin"] == "auto"
    simulation = tmp_path.resolve() / "simulation" / "editorial.sqlite3"
    with EditorialStore(simulation, simulation=True):
        pass
    with pytest.raises(EditorialError, match="publication_simulation_forbidden"):
        export_file(simulation, output, policy=_policy())


def test_corrupt_persisted_publication_data_fails_closed(tmp_path: Path) -> None:
    path = _store(tmp_path.resolve() / "store" / "editorial.sqlite3")
    with EditorialStore(path, simulation=False) as store:
        raw = store.connection.execute("SELECT result FROM verifications").fetchone()[0]
        value = copy.deepcopy(io.decode(raw.encode()))
        value["evidence"][0]["url"] = "javascript:alert(1)"
        with store.transaction():
            store.connection.execute(
                "UPDATE verifications SET result=?", (io.encode(value).decode(),)
            )
    with EditorialStore(path, simulation=False, readonly=True) as store:
        with pytest.raises(EditorialError, match="publication_store_invalid"):
            exportable(store, policy=_policy())


def test_private_policy_is_explicit_and_default_remains_deny_all(tmp_path: Path) -> None:
    from waagd_discovery.editorial.publication_policy import load_publication_policy

    private = tmp_path.resolve() / "policy"
    private.mkdir(mode=0o700)
    private.chmod(0o700)
    path = private / "publication.yaml"
    path.write_text(
        "publication:\n"
        "  automatic_enabled: true\n"
        "  version: publication-policy-v1\n"
        "  maximum_age_hours: 168\n"
    )
    path.chmod(0o600)
    assert load_publication_policy(None).automatic_enabled is False
    assert load_publication_policy(path).automatic_enabled is True
    path.chmod(0o644)
    with pytest.raises(EditorialError, match="publication_policy_unreadable"):
        load_publication_policy(path)


@pytest.mark.usefixtures("publication_clock")
def test_delivery_id_is_not_in_stable_editorial_identity() -> None:
    from waagd_discovery.editorial.publication import _payload

    item, verified, ready = candidate(), verification("VERIFIED"), decision("READY_FOR_REVIEW")
    ready["risks"] = []
    first = _payload(item, verified, ready, inbox()["delivery_id"], 1, _policy())
    second = _payload(item, verified, ready, "4db343d2-d078-4f4d-858c-32531e6d79a4", 1, _policy())
    assert first == second
