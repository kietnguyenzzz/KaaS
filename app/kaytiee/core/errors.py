"""Exception hierarchy. CLI maps these to clean messages instead of tracebacks."""


class KaytieeError(Exception):
    """Base class for expected, user-reportable errors."""


class ConfigurationError(KaytieeError):
    """Invalid or missing configuration."""


class UnsafePathError(KaytieeError):
    """A path escapes its allowed root or is otherwise unsafe."""


class InvalidTransitionError(KaytieeError):
    """A content review state transition that the workflow does not allow."""


class VideoError(KaytieeError):
    """Base class for video rendering pipeline failures."""


class VideoInputError(VideoError):
    """Invalid, missing, or unsupported input asset, audio, subtitle, or render job."""


class EncoderError(VideoError):
    """Video encoder unavailable or failed due to hardware/driver incompatibility."""


class FFmpegRenderError(VideoError):
    """FFmpeg execution failed (input, filter graph, or runtime error)."""


class VideoValidationError(VideoError):
    """Rendered output failed ffprobe verification."""


class AIError(KaytieeError):
    """Base class for AI provider and content generation failures."""


class AIAuthError(AIError):
    """Missing, invalid, or unauthorized AI provider credentials."""


class AIRateLimitError(AIError):
    """Provider rate limit exceeded or per-run request budget reached."""


class AINetworkError(AIError):
    """Transient network, timeout, or upstream server error."""


class AITimeoutError(AINetworkError):
    """AI provider request timed out."""


class AITokenLimitError(AIError):
    """Input or output exceeded the model's token limit."""


class AIResponseError(AIError):
    """Provider returned empty, malformed, or schema-invalid content."""
