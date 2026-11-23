import json
import logging
import subprocess

from .config import Settings

logger = logging.getLogger(__name__)


class DeckError(Exception):
    """deck could not answer; the message is safe to show to the client."""


def run_deck_json(settings: Settings, arguments: list[str], keys: tuple[str, ...]) -> dict:
    # No shell and no input: every request value is one element of this list.
    command = [settings.deck_command, *arguments, "--json"]
    try:
        completed = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=settings.deck_timeout_seconds,
        )
    except subprocess.TimeoutExpired as error:
        logger.error("%s timed out after %s s", command, settings.deck_timeout_seconds)
        raise DeckError("deck timed out") from error
    except OSError as error:
        logger.error("%s could not start: %s", command, error)
        raise DeckError("deck could not be started") from error
    if completed.returncode != 0:
        logger.error(
            "%s exited %s: %s",
            command,
            completed.returncode,
            completed.stderr.decode("utf-8", "replace"),
        )
        raise DeckError("deck failed")
    try:
        result = json.loads(completed.stdout)
    except ValueError as error:
        logger.error("%s printed output that is not JSON: %s", command, error)
        raise DeckError("deck did not print JSON") from error
    if not isinstance(result, dict) or not all(
        isinstance(result.get(key), list) for key in keys
    ):
        logger.error("%s printed JSON without these lists: %s", command, keys)
        raise DeckError("deck printed an unexpected shape")
    return result
