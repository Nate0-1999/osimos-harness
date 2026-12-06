from harness.seed_identity import seed_batch_uid


def test_seed_batch_uid_is_stable_and_document_specific() -> None:
    """F042 and the M2Y3 charge require every seed entrance to replay one exact document
    identity instead of minting duplicate corpus work after an ambiguous response.
    """

    markdown = "# Garden\n\nSeed batches require explicit owner consent."

    assert seed_batch_uid("garden.md", markdown) == seed_batch_uid("garden.md", markdown)
    assert seed_batch_uid("garden.md", markdown).version == 8
    assert seed_batch_uid("garden.md", markdown) != seed_batch_uid("other.md", markdown)


def test_published_seed_identity_is_stable_across_palace_versions():
    """A-033: a seed retried on the previous Palace addresses its original stored batch."""
    assert str(seed_batch_uid("notes.md", "# Rules\n", principal_id="owner")) == (
        "481efb20-72bd-8e9f-87bd-23df46904c3f"
    )
