import json
import logging

log = logging.getLogger(__name__)


def load_config(path):
    try:
        with open(path) as handle:
            return json.load(handle)
    except json.JSONDecodeError:
        log.exception("config %s is not valid JSON", path)
        raise
