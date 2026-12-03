"""
Unit tests for Option B: Multi-resolution artifact generator.

Verifies deterministic, zero-LLM-cost artifact generation:
1. raw.md with chunk anchors (<!-- chunk:c_0000 -->)
2. dense_facts.md (~25-30% of raw.md, preserving numbers/tables/code, [c_xxx] back-refs)
3. hierarchical_summary.md (~8-10% of raw.md, H1-H3 tree + entity index)

All tests use zero LLM calls.
"""

from __future__ import annotations

from open_notebook.preprocess.artifacts import (
    CHUNK_TARGET_CHARS,
    _anchor_chunks,
    _extract_dense_facts,
    _extract_hierarchical_summary,
    _is_boilerplate,
    _sentence_salience,
    _split_into_chunks,
    generate_artifacts,
    get_chunk_anchor,
    get_text_at_chunk,
)

# ── Deterministic test source: 150K-char markdown with mixed content ──────

_TEST_SOURCE = """# Project Alpha: Quarterly Review

## Executive Summary

Project Alpha is a multi-phase initiative to deploy machine learning infrastructure
across three regions. The project began in January 2024 and has a total budget
of $4.2 million across 18 months. As of March 2025, we have completed 6 of 12
milestones and are tracking at 92% of planned velocity.

Key stakeholders include Sarah Chen (VP Engineering), Marcus Rodriguez (CTO),
and Emily Watson (Product Lead). The technical advisory board consists of
Dr. Alan Turing Institute, MIT CSAIL, and Stanford HAI.

## Architecture Overview

### Compute Layer

The compute layer runs on Kubernetes clusters in us-east-1, eu-west-1, and
ap-southeast-1. Each cluster has 500 nodes running Ubuntu 22.04 LTS with
NVIDIA H100 GPUs (80GB VRAM each). The total GPU count is 4,000 across all
regions, delivering approximately 2.1 exaflops of AI compute capacity.

Cluster auto-scaling is configured with a minimum of 100 nodes and maximum
of 600 nodes per region. Spot instances account for 40% of compute spend,
saving approximately $180,000 per month compared to on-demand pricing.

### Storage Layer

Data is stored in a multi-tier architecture:

| Tier | Technology | Capacity | Cost/TB/Month | Use Case |
|------|------------|----------|---------------|----------|
| Hot | NVMe SSD | 500 TB | $80 | Active training data |
| Warm | S3 Standard | 2 PB | $23 | Model checkpoints |
| Cold | S3 Glacier | 10 PB | $4 | Archive and compliance |

Total storage footprint: 12.5 PB with 3x replication for durability.
Backup windows are 02:00-04:00 UTC daily with RPO of 4 hours.

### Network Layer

The network uses 100 Gbps interconnects between regions with 99.99% SLA.
Latency between us-east-1 and eu-west-1 averages 78ms. Cross-region data
transfer costs $0.02 per GB, totaling approximately $45,000 monthly.

DNS is managed via Cloudflare with 12 edge locations. SSL termination
happens at the edge using TLS 1.3 certificates auto-renewed every 90 days.

## Implementation Timeline

### Phase 1: Foundation (Q1 2024)

- Provision base infrastructure: January 15 - February 28, 2024
- Deploy monitoring stack (Prometheus, Grafana): March 1-15, 2024
- Security audit and penetration testing: March 20-31, 2024
- Budget spent: $850,000
- Headcount: 12 engineers

### Phase 2: Training Infrastructure (Q2-Q3 2024)

- GPU cluster provisioning: April 1 - May 31, 2024
- Distributed training framework (PyTorch DDP): June 1 - July 15, 2024
- Checkpointing and recovery: July 16 - August 31, 2024
- Budget spent: $1.9 million
- Headcount: 24 engineers

### Phase 3: Production Rollout (Q4 2024-Q1 2025)

- Canary deployments: October 1 - November 15, 2024
- Production traffic shift: November 16 - December 31, 2024
- Multi-region failover testing: January 5-19, 2025
- Budget spent: $1.45 million
- Headcount: 36 engineers

## Risk Register

| Risk | Probability | Impact | Mitigation | Owner |
|------|-------------|--------|------------|-------|
| GPU supply shortage | High | High | Multi-vendor (NVIDIA + AMD) | Marcus |
| Data sovereignty | Medium | High | Regional data residency | Sarah |
| Cost overrun | Medium | Medium | Spot instances + budgets | Emily |
| Vendor lock-in | Low | Medium | Abstraction layer + open formats | Alan |

## Conclusion

Project Alpha remains on track for full production launch by Q2 2025. Total
projected spend is $4.2 million against a $5 million cap. ROI is projected
at 340% over 3 years based on operational efficiency gains of $1.8M annually.

Contact: support@project-alpha.internal | Emergency: +1-555-0100
"""

# Repeat to reach ~150K chars
REPEAT_FACTOR = 15


def _make_large_source() -> str:
    """Build a ~150K-char markdown source by repeating the test source."""
    parts = []
    for i in range(REPEAT_FACTOR):
        parts.append(f"## Section {i+1}\n\n{_TEST_SOURCE}")
    return "\n\n".join(parts)


# ── Tests ──────────────────────────────────────────────────────────────────


class TestChunkAnchoring:
    """raw.md chunk anchoring tests."""

    def test_split_into_chunks_creates_anchors(self):
        text = "Paragraph one. " * 2000  # ~22K chars
        chunks = _split_into_chunks(text, target_chars=CHUNK_TARGET_CHARS)
        assert len(chunks) > 0
        # Each chunk should be roughly target size
        for chunk in chunks[:-1]:  # Last chunk may be smaller
            assert len(chunk) <= CHUNK_TARGET_CHARS * 1.5

    def test_anchor_chunks_adds_markers(self):
        chunks = ["First chunk content.", "Second chunk content."]
        result = _anchor_chunks(chunks)
        assert "<!-- chunk:c_0000 -->" in result
        assert "<!-- chunk:c_0001 -->" in result
        assert "First chunk content." in result
        assert "Second chunk content." in result

    def test_get_chunk_anchor(self):
        text = "Some text <!-- chunk:c_0005 --> more text"
        assert get_chunk_anchor(text, 5) is None   # Before anchor starts
        assert get_chunk_anchor(text, 15) == "c_0005"  # Inside/after anchor

    def test_get_text_at_chunk(self):
        chunks = ["Alpha content here.", "Beta content here."]
        raw = _anchor_chunks(chunks)
        extracted = get_text_at_chunk(raw, "c_0000")
        assert extracted == "Alpha content here."
        extracted = get_text_at_chunk(raw, "c_0001")
        assert extracted == "Beta content here."


class TestDenseFacts:
    """dense_facts.md extractive compression tests."""

    def test_preserves_headings(self):
        text = "# Main Title\n\nSome paragraph text here.\n\n## Subsection\n\nMore text."
        result = _extract_dense_facts(text)
        assert "# Main Title" in result
        assert "## Subsection" in result

    def test_preserves_code_blocks(self):
        text = "Some text.\n\n```python\ndef hello():\n    print(\"world\")\n```\n\nMore text."
        result = _extract_dense_facts(text)
        assert "```python" in result
        assert "def hello():" in result

    def test_preserves_tables(self):
        text = "Intro.\n\n| Col A | Col B |\n|-------|-------|\n| 1 | 2 |\n| 3 | 4 |\n\nOutro."
        result = _extract_dense_facts(text)
        assert "| Col A | Col B |" in result
        assert "| 1 | 2 |" in result

    def test_preserves_numbers_and_dates(self):
        text = "The project costs $4.2 million and started in January 2024. Some other text."
        result = _extract_dense_facts(text)
        assert "$4.2 million" in result
        assert "2024" in result

    def test_adds_chunk_back_references(self):
        raw = "<!-- chunk:c_0000 -->\nSome important fact here.\n\n<!-- chunk:c_0001 -->\nAnother fact."
        result = _extract_dense_facts(raw)
        # Should have [c_0000] or [c_0001] back-references
        assert "[c_0000]" in result or "[c_0001]" in result

    def test_strips_boilerplate(self):
        text = (
            "Cookie policy: this site uses cookies. "
            "Important business fact: revenue is $5M. "
            "Subscribe to our newsletter for updates. "
            "All rights reserved."
        )
        result = _extract_dense_facts(text)
        assert "$5M" in result
        assert "Cookie policy" not in result
        assert "newsletter" not in result
        assert "All rights reserved" not in result

    def test_size_reduction_ratio(self):
        """dense_facts should be ~25-30% of raw.md char count."""
        large = _make_large_source()
        raw_chunks = _split_into_chunks(large, CHUNK_TARGET_CHARS)
        raw_anchored = _anchor_chunks(raw_chunks)
        dense = _extract_dense_facts(raw_anchored)
        ratio = len(dense) / len(raw_anchored)
        assert 0.15 <= ratio <= 0.50, f"dense_facts ratio {ratio:.2f} outside expected range"

    def test_deterministic(self):
        """Same input always produces same output."""
        text = "Test content with $1M in 2024. Some other info here."
        result1 = _extract_dense_facts(text)
        result2 = _extract_dense_facts(text)
        assert result1 == result2


class TestHierarchicalSummary:
    """hierarchical_summary.md tests."""

    def test_extracts_heading_tree(self):
        text = "# Top Level\n\nContent.\n\n## Second Level\n\nMore content.\n\n### Third Level\n\nDeep content."
        result = _extract_hierarchical_summary(text)
        assert "# Top Level" not in result  # Headings are rendered as list items
        assert "Top Level" in result
        assert "Second Level" in result
        assert "Third Level" in result

    def test_includes_entity_index(self):
        text = "Sarah Chen and Marcus Rodriguez met at Google in January 2024. The budget was $4.2 million."
        result = _extract_hierarchical_summary(text)
        assert "Entity Index" in result
        assert "Sarah Chen" in result or "Marcus Rodriguez" in result
        assert "$4.2 million" in result or "2024" in result

    def test_size_reduction_ratio(self):
        """hierarchical_summary should be ~8-10% of raw.md char count."""
        large = _make_large_source()
        raw_chunks = _split_into_chunks(large, CHUNK_TARGET_CHARS)
        raw_anchored = _anchor_chunks(raw_chunks)
        summary = _extract_hierarchical_summary(raw_anchored)
        ratio = len(summary) / len(raw_anchored)
        assert 0.05 <= ratio <= 0.20, f"summary ratio {ratio:.2f} outside expected range"

    def test_deterministic(self):
        text = "# Title\n\nContent with Sarah Chen in 2024."
        result1 = _extract_hierarchical_summary(text)
        result2 = _extract_hierarchical_summary(text)
        assert result1 == result2


class TestGenerateArtifacts:
    """End-to-end generate_artifacts tests."""

    def test_generates_all_three_tiers(self):
        large = _make_large_source()
        artifacts = generate_artifacts(large, source_id="test-source-1")
        assert artifacts.raw
        assert artifacts.dense_facts
        assert artifacts.hierarchical_summary
        assert artifacts.chunk_count > 0
        assert artifacts.raw_char_count > 0
        assert artifacts.dense_facts_char_count > 0
        assert artifacts.summary_char_count > 0
        assert artifacts.generated_at is not None

    def test_chunk_anchors_present(self):
        large = _make_large_source()
        artifacts = generate_artifacts(large)
        assert "<!-- chunk:c_0000 -->" in artifacts.raw
        assert "<!-- chunk:c_0001 -->" in artifacts.raw

    def test_dense_facts_has_back_references(self):
        large = _make_large_source()
        artifacts = generate_artifacts(large)
        # dense_facts should reference chunk anchors
        assert "[c_" in artifacts.dense_facts

    def test_size_ratios(self):
        large = _make_large_source()
        artifacts = generate_artifacts(large)
        dense_ratio = artifacts.dense_facts_char_count / artifacts.raw_char_count
        summary_ratio = artifacts.summary_char_count / artifacts.raw_char_count
        assert 0.15 <= dense_ratio <= 0.50, f"dense ratio {dense_ratio:.2f}"
        assert 0.05 <= summary_ratio <= 0.20, f"summary ratio {summary_ratio:.2f}"

    def test_deterministic(self):
        large = _make_large_source()
        a1 = generate_artifacts(large, source_id="x")
        a2 = generate_artifacts(large, source_id="x")
        assert a1.raw == a2.raw
        assert a1.dense_facts == a2.dense_facts
        assert a1.hierarchical_summary == a2.hierarchical_summary
        assert a1.chunk_count == a2.chunk_count

    def test_empty_input(self):
        artifacts = generate_artifacts("")
        assert artifacts.raw == ""
        assert artifacts.dense_facts == ""
        assert artifacts.hierarchical_summary == ""
        assert artifacts.chunk_count == 0


class TestBoilerplateAndSalience:
    """Helper function tests."""

    def test_is_boilerplate(self):
        assert _is_boilerplate("Cookie policy: this site uses cookies.")
        assert _is_boilerplate("Subscribe to our newsletter for updates.")
        assert _is_boilerplate("All rights reserved.")
        assert not _is_boilerplate("Revenue grew 20% in Q3.")
        assert not _is_boilerplate("")

    def test_sentence_salience(self):
        all_sents = ["Revenue is $5M in 2024.", "The sky is blue.", "Meeting at 3pm."]
        high = _sentence_salience("Revenue is $5M in 2024.", all_sents)
        low = _sentence_salience("The sky is blue.", all_sents)
        assert high > low, f"High salience {high} should exceed low {low}"
