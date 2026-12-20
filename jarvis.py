import sys

from jarvis_app.logger import get_logger
from jarvis_app.startup import acquire_single_instance
from jarvis_app.ui import JarvisOrb

log = get_logger("jarvis.main")


def main():
    mutex = acquire_single_instance()
    if mutex is None:
        log.info("Jarvis is already running.")
        sys.exit(0)
    JarvisOrb().run()


if __name__ == "__main__":
    main()
