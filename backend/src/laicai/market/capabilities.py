"""Capability restrictions never imply approval for research or source access."""

from collections.abc import Mapping


def research_disabled(instrument: object) -> bool:
    """Only an explicit disabled research capability is a quote-only restriction."""
    capabilities = (
        instrument.get("capabilities")
        if isinstance(instrument, Mapping)
        else getattr(instrument, "capabilities", None)
    )
    if not isinstance(capabilities, Mapping):
        return False
    research = capabilities.get("research")
    status = (
        research.get("status")
        if isinstance(research, Mapping)
        else getattr(research, "status", None)
    )
    return isinstance(status, str) and status == "disabled"
