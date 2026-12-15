# -*- coding: utf-8 -*-
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from web import config
import uvicorn
if __name__ == "__main__":
    uvicorn.run("web.app:app", host=config.HOST, port=config.PORT, reload=False)
