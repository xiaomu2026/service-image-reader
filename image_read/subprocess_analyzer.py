import importlib
import sys


_module = importlib.import_module("subprocess_analyzer")
sys.modules[__name__] = _module
setattr(sys.modules[__package__], "subprocess_analyzer", _module)
