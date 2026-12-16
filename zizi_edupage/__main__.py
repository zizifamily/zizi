"""First EduPage setup, run by a parent in a terminal (the password is never shown):

    .venv/bin/python -m zizi_edupage
"""

from getpass import getpass

from zizi_core import credentials

from . import DISCLAIMER, PASSWORD, USERNAME, EdupageSetupError, login


def main() -> None:
    print(DISCLAIMER, end="\n\n")
    username = input("EduPage – prihlasovacie meno (e-mail): ").strip()
    password = getpass("EduPage – heslo (nezobrazuje sa): ")
    try:
        edupage = login(username, password, code_prompt=lambda: input("Kód z e-mailu alebo z aplikácie EduPage: "))
    except EdupageSetupError as exc:
        raise SystemExit(str(exc))
    credentials.put({USERNAME: username, PASSWORD: password})
    print("Prihlásenie funguje, heslo je uložené na Mac mini (nie v rodinnej pamäti).")
    try:
        print("Školy na účte:", ", ".join(s.subdomain for s in edupage.get_school_accounts()) or "-")
    except Exception as exc:   # informative only: a parent account lists its schools
        print("Zoznam škôl sa nepodarilo načítať:", type(exc).__name__)


main()
