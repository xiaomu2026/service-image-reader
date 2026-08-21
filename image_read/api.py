import importlib
import sys


_module = importlib.import_module("api")
sys.modules[__name__] = _module
setattr(sys.modules[__package__], "api", _module)
