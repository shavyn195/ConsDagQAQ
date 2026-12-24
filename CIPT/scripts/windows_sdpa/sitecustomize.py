"""Project-scoped Windows SDPA process. Avoid importing incompatible optional CUDA wheels."""
import sys

if sys.platform == "win32":
    sys.modules["flash_attn"] = None
