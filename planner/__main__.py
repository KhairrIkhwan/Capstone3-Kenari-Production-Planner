import os

from .web import create_app

create_app().run(host="0.0.0.0", port=int(os.getenv("PLANNER_PORT", "3000")), threaded=True, use_reloader=False)
