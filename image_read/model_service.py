import importlib
import sys


_module = importlib.import_module("model_service")
sys.modules[__name__] = _module
setattr(sys.modules[__package__], "model_service", _module)
