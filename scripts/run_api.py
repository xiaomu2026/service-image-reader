#!/usr/bin/env python3

import sys
import os
from pathlib import Path

import uvicorn

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from image_read.api import create_app


if __name__ == "__main__":
    app = create_app(start_worker=True)
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
