"""Public service-layer exports for the M4 recording library."""

from .recordings import RecordingService
from .titles import DeepSeekTitleGenerator, TitleGenerationError, TitleService

__all__ = ["RecordingService", "TitleService", "TitleGenerationError", "DeepSeekTitleGenerator"]

