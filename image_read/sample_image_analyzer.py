import importlib
import sys


_module = importlib.import_module("sample_image_analyzer")
sys.modules[__name__] = _module
setattr(sys.modules[__package__], "sample_image_analyzer", _module)
