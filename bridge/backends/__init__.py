"""Pluggable speaker backend adapters for AttenuatorFM Home Bridge."""

from bridge.backends.base import MultiBackendManager, NowPlayingInfo, SpeakerBackend, SpeakerInfo

__all__ = ["SpeakerBackend", "SpeakerInfo", "NowPlayingInfo", "MultiBackendManager"]
