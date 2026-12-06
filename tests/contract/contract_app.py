"""Live-contract Spine factory with deterministic, local-only embeddings."""

from __future__ import annotations

import json
import math
from collections.abc import Sequence

from spine.embeddings import EmbeddingInputError
from spine.main import create_app as create_spine_app

DIMENSIONS = 1536
CUT_FACT = "The contract notebook uses grid paper."
LAMP = "The contract lighthouse lamp is amber."


def _basis(axis: int) -> list[float]:
    vector = [0.0] * DIMENSIONS
    vector[axis] = 1.0
    return vector


def _with_cosine(score: float, *, axis: int, other_axis: int) -> list[float]:
    vector = [0.0] * DIMENSIONS
    vector[axis] = score
    vector[other_axis] = math.sqrt(1.0 - score**2)
    return vector


VECTORS = {
    "A contract test must reject an exact duplicate memory body.": _basis(0),
    "The Palace stores durable memories for the owner and retrieves them when relevant.": (
        _basis(2)
    ),
    "The Palace keeps persistent memories for its owner and finds the useful records later.": (
        _with_cosine(0.85, axis=2, other_axis=3)
    ),
    "H2 CAS original": _basis(4),
    "H2 CAS patched": _basis(5),
    LAMP: _basis(6),
    "# Dock\n" + LAMP: _basis(8),
    "What colour is the contract lighthouse lamp?": _basis(6),
    CUT_FACT: _basis(7),
}


class ContractEmbeddingProvider:
    """Serve only the vectors explicitly used by the live contract scenarios."""

    model = "h2-contract-embedding-1536"
    dimensions = DIMENSIONS

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        try:
            return [list(VECTORS[text]) for text in texts]
        except KeyError as exc:
            raise EmbeddingInputError(
                f"live-contract embedding fixture has no vector for {exc.args[0]!r}"
            ) from exc


def create_app():
    """Compose the production Spine app with its enacted provider-injection seam."""

    app = create_spine_app(embedding_provider=ContractEmbeddingProvider())
    app.state.extractor.provider = ContractExtractor()
    return app


class ContractExtractor:
    async def resolve_model(self, *_):
        return "contract"

    async def complete(self, messages, **kwargs):
        if LAMP in messages[-1]["content"]:
            if "RememberDraft" in messages[-1]["content"]:
                return json.dumps(dict(label="Lighthouse lamp", keywords=["lamp", "amber"]))
            if "SeedSplitDraft" in messages[-1]["content"]:
                return json.dumps(
                    {
                        "candidates": [
                            dict(
                                label="Lighthouse lamp",
                                body=LAMP,
                                kind="fact",
                                keywords=["lamp", "amber"],
                            )
                        ]
                    }
                )
            return json.dumps({"verdict": "new", "target_ids": []})
        assert CUT_FACT in messages[-1]["content"]
        if messages[0]["content"].startswith("Compare one"):
            return json.dumps({"verdict": "new", "target_ids": []})
        return json.dumps(
            {
                "working_summary": CUT_FACT,
                "open_loops": [],
                "candidates": [
                    dict(
                        label="Grid paper",
                        body=CUT_FACT,
                        kind="fact",
                        keywords=["grid", "paper"],
                        source_message_ids=["m0"],
                    )
                ],
            }
        )

    def finish(self, *_):
        pass
