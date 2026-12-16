"""EduPage for Zizi: a parent account's schools, children, grades and messages, read only.

Uses the unofficial edupage-api library (it reads the same pages a parent sees on the
web), so it lives in the app virtualenv. Credentials come from zizi_core.credentials.
"""

from __future__ import annotations

from edupage_api import Edupage

from zizi_core import credentials

USERNAME, PASSWORD = "edupage.username", "edupage.password"
# Shown wherever EduPage is set up: the family should know what they rely on.
DISCLAIMER = ("Prepojenie s EduPage je neoficiálne: Zizi číta tie isté stránky, ktoré vidíš na webe, "
              "pomocou komunitnej knižnice, nie cez rozhranie od EduPage. Keď EduPage zmení svoj web, "
              "môže prestať fungovať, kým sa knižnica neopraví, a EduPage ho nepodporuje. Zizi z EduPage "
              "iba číta, nič neposiela.")


class EdupageSetupError(Exception):
    """Logging in did not work; the message is safe to show the user."""


def login(username: str | None = None, password: str | None = None, code_prompt=None) -> Edupage:
    """A logged-in parent session through portal.edupage.org (one account, every school).

    *code_prompt* is asked for the second-factor code when EduPage wants one; without it a
    two-factor login fails with a clear message instead of waiting."""
    username = username or credentials.get(USERNAME)
    password = password or credentials.get(PASSWORD)
    if not (username and password):
        raise EdupageSetupError("EduPage nie je nastavený: chýba meno alebo heslo.")
    edupage = Edupage()
    try:
        second_factor = edupage.login_auto(username, password)
    except Exception as exc:   # the library raises its own types for every login failure
        raise EdupageSetupError(f"Prihlásenie do EduPage zlyhalo: {type(exc).__name__}.") from exc
    if second_factor is not None:
        if code_prompt is None:
            raise EdupageSetupError("EduPage chce potvrdenie prihlásenia (dvojfaktor). Spusti nastavenie znova.")
        second_factor.finish_with_code(code_prompt())
    return edupage
