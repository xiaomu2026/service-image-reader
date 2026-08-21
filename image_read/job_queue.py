import importlib
import sys


_module = importlib.import_module("job_queue")
sys.modules[__name__] = _module
setattr(sys.modules[__package__], "job_queue", _module)
