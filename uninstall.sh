#!/bin/bash
# Zizi – uninstaller for a Mac that runs Zizi.
#
#   curl -fsSL https://zizifamily.com/uninstall.sh | bash
#
# It asks before anything is removed, then:
#   1. stops Zizi's services (sk.zizi.*: Zizi, Hermes, Ollama, Wikipedia) and removes them
#   2. moves the family's data (database, photos, passwords, Wikipedia) out of the way to
#      ~/Zizi-data-<date>, or deletes it when the parent says so
#   3. deletes Zizi's code, its helper programs in ~/opt and its logs
#   4. deletes Hermes and the language models, unless the parent keeps them for other uses
# Nothing outside the home folder is deleted except the services in /Library/LaunchDaemons.
#
# Paths come from the installed services, so a Zizi installed elsewhere is found too.
# Answers without asking (for tests): ZIZI_UNINSTALL=1, ZIZI_DELETE_DATA=0|1,
# ZIZI_DELETE_HERMES=0|1, ZIZI_DELETE_MODELS=0|1; ZIZI_SKIP_SERVICES=1 leaves the services alone.

set -euo pipefail
shopt -s nullglob

# ---------- texts in the Mac's language (English when Zizi does not speak it) ----------
LANG_FIRST="$(defaults read -g AppleLanguages 2>/dev/null | sed -n '2p' | tr -d ' ",' | cut -c1-2 || true)"
t() {
  case "$LANG_FIRST:$1" in
    sk:intro)  echo "Odinštalovanie Zizi z tohto Macu: služby (Zizi, Hermes, Ollama, Wikipédia), kód a pomocné programy." ;;
    sk:sure)   echo "Naozaj odinštalovať Zizi? [a/N]" ;;
    sk:data)   echo "Zmazať aj rodinné údaje (databáza, fotky, heslá, Wikipédia)? Ak nie, presuniem ich do ${keep_to:-}. [a/N]" ;;
    sk:hermes) echo "Zmazať aj agenta Hermes s jeho rozhovormi? Ak ho používaš aj bez Zizi, odpovedz nie. [A/n]" ;;
    sk:models) echo "Zmazať aj jazykové modely Ollama a rozpoznávanie reči (~40 GB)? Ak Ollamu používaš aj na iné, odpovedz nie. [A/n]" ;;
    sk:services) echo "Zastavujem služby (Mac sa spýta na heslo správcu)" ;;
    sk:files)  echo "Mažem súbory" ;;
    sk:cancel) echo "Nič som nezmazal." ;;
    sk:done)   echo "Hotovo, Zizi je z tohto Macu preč." ;;
    sk:kept)   echo "Rodinné údaje ostali v:" ;;
    sk:root)   echo "Nespúšťaj odinštalovanie cez sudo; o heslo sa spýta samo." ;;
    cs:intro)  echo "Odinstalace Zizi z tohoto Macu: služby (Zizi, Hermes, Ollama, Wikipedie), kód a pomocné programy." ;;
    cs:sure)   echo "Opravdu odinstalovat Zizi? [a/N]" ;;
    cs:data)   echo "Smazat i rodinná data (databáze, fotky, hesla, Wikipedie)? Pokud ne, přesunu je do ${keep_to:-}. [a/N]" ;;
    cs:hermes) echo "Smazat i agenta Hermes s jeho rozhovory? Pokud ho používáš i bez Zizi, odpověz ne. [A/n]" ;;
    cs:models) echo "Smazat i jazykové modely Ollama a rozpoznávání řeči (~40 GB)? Pokud Ollamu používáš i na jiné věci, odpověz ne. [A/n]" ;;
    cs:services) echo "Zastavuji služby (Mac se zeptá na heslo správce)" ;;
    cs:files)  echo "Mažu soubory" ;;
    cs:cancel) echo "Nic jsem nesmazal." ;;
    cs:done)   echo "Hotovo, Zizi je z tohoto Macu pryč." ;;
    cs:kept)   echo "Rodinná data zůstala v:" ;;
    cs:root)   echo "Nespouštěj odinstalaci přes sudo; o heslo se zeptá sama." ;;
    de:intro)  echo "Zizi wird von diesem Mac entfernt: Dienste (Zizi, Hermes, Ollama, Wikipedia), Code und Hilfsprogramme." ;;
    de:sure)   echo "Zizi wirklich deinstallieren? [j/N]" ;;
    de:data)   echo "Auch die Daten der Familie löschen (Datenbank, Fotos, Passwörter, Wikipedia)? Wenn nicht, verschiebe ich sie nach ${keep_to:-}. [j/N]" ;;
    de:hermes) echo "Auch den Hermes-Agenten mit seinen Gesprächen löschen? Wenn Sie ihn auch ohne Zizi nutzen, antworten Sie mit Nein. [J/n]" ;;
    de:models) echo "Auch die Ollama-Sprachmodelle und die Spracherkennung löschen (~40 GB)? Wenn Sie Ollama auch anderweitig nutzen, antworten Sie mit Nein. [J/n]" ;;
    de:services) echo "Dienste werden gestoppt (der Mac fragt nach dem Administratorpasswort)" ;;
    de:files)  echo "Dateien werden gelöscht" ;;
    de:cancel) echo "Es wurde nichts gelöscht." ;;
    de:done)   echo "Fertig, Zizi ist von diesem Mac entfernt." ;;
    de:kept)   echo "Die Daten der Familie liegen jetzt in:" ;;
    de:root)   echo "Bitte starten Sie die Deinstallation nicht mit sudo; sie fragt selbst nach dem Passwort." ;;
    pl:intro)  echo "Odinstalowanie Zizi z tego Maca: usługi (Zizi, Hermes, Ollama, Wikipedia), kod i programy pomocnicze." ;;
    pl:sure)   echo "Na pewno odinstalować Zizi? [y/N]" ;;
    pl:data)   echo "Usunąć też dane rodziny (baza danych, zdjęcia, hasła, Wikipedia)? Jeśli nie, przeniosę je do ${keep_to:-}. [y/N]" ;;
    pl:hermes) echo "Usunąć też agenta Hermes razem z jego rozmowami? Jeśli używacie go także bez Zizi, odpowiedzcie nie. [Y/n]" ;;
    pl:models) echo "Usunąć też modele językowe Ollama i rozpoznawanie mowy (~40 GB)? Jeśli używacie Ollamy także do czegoś innego, odpowiedzcie nie. [Y/n]" ;;
    pl:services) echo "Zatrzymuję usługi (Mac poprosi o hasło administratora)" ;;
    pl:files)  echo "Usuwam pliki" ;;
    pl:cancel) echo "Nic nie zostało usunięte." ;;
    pl:done)   echo "Gotowe, Zizi została usunięta z tego Maca." ;;
    pl:kept)   echo "Dane rodziny zostały w:" ;;
    pl:root)   echo "Nie uruchamiajcie odinstalowania przez sudo; samo poprosi o hasło." ;;
    hu:intro)  echo "A Zizi eltávolítása erről a Macről: szolgáltatások (Zizi, Hermes, Ollama, Wikipédia), kód és segédprogramok." ;;
    hu:sure)   echo "Biztosan eltávolítja a Zizit? [y/N]" ;;
    hu:data)   echo "A család adatait is törli (adatbázis, fényképek, jelszavak, Wikipédia)? Ha nem, áthelyezem őket ide: ${keep_to:-}. [y/N]" ;;
    hu:hermes) echo "A Hermes ügynököt is törli a beszélgetéseivel együtt? Ha Zizi nélkül is használja, válaszoljon nemmel. [Y/n]" ;;
    hu:models) echo "Az Ollama nyelvi modelljeit és a beszédfelismerést is törli (~40 GB)? Ha az Ollamát másra is használja, válaszoljon nemmel. [Y/n]" ;;
    hu:services) echo "Szolgáltatások leállítása (a Mac kéri a rendszergazdai jelszót)" ;;
    hu:files)  echo "Fájlok törlése" ;;
    hu:cancel) echo "Semmi sem lett törölve." ;;
    hu:done)   echo "Kész, a Zizi lekerült erről a Macről." ;;
    hu:kept)   echo "A család adatai itt maradtak:" ;;
    hu:root)   echo "Ne a sudo paranccsal indítsa az eltávolítást; a jelszót maga fogja kérni." ;;
    ro:intro)  echo "Dezinstalarea Zizi de pe acest Mac: serviciile (Zizi, Hermes, Ollama, Wikipedia), codul și programele ajutătoare." ;;
    ro:sure)   echo "Sigur dezinstalați Zizi? [y/N]" ;;
    ro:data)   echo "Ștergeți și datele familiei (baza de date, fotografii, parole, Wikipedia)? Dacă nu, le mut în ${keep_to:-}. [y/N]" ;;
    ro:hermes) echo "Ștergeți și agentul Hermes, cu tot cu conversațiile lui? Dacă îl folosiți și fără Zizi, răspundeți nu. [Y/n]" ;;
    ro:models) echo "Ștergeți și modelele de limbaj Ollama și recunoașterea vorbirii (~40 GB)? Dacă folosiți Ollama și pentru altceva, răspundeți nu. [Y/n]" ;;
    ro:services) echo "Opresc serviciile (Mac-ul vă cere parola de administrator)" ;;
    ro:files)  echo "Șterg fișierele" ;;
    ro:cancel) echo "Nu am șters nimic." ;;
    ro:done)   echo "Gata, Zizi a fost ștearsă de pe acest Mac." ;;
    ro:kept)   echo "Datele familiei au rămas în:" ;;
    ro:root)   echo "Nu rulați dezinstalarea cu sudo; vă cere singură parola." ;;
    es:intro)  echo "Desinstalar Zizi de este Mac: los servicios (Zizi, Hermes, Ollama, Wikipedia), el código y los programas auxiliares." ;;
    es:sure)   echo "¿Seguro que quieres desinstalar Zizi? [y/N]" ;;
    es:data)   echo "¿Borrar también los datos de la familia (base de datos, fotos, contraseñas, Wikipedia)? Si no, los muevo a ${keep_to:-}. [y/N]" ;;
    es:hermes) echo "¿Borrar también el agente Hermes con sus conversaciones? Si lo usas también sin Zizi, responde que no. [Y/n]" ;;
    es:models) echo "¿Borrar también los modelos de lenguaje de Ollama y el reconocimiento de voz (~40 GB)? Si usas Ollama para otras cosas, responde que no. [Y/n]" ;;
    es:services) echo "Deteniendo los servicios (el Mac pedirá la contraseña de administrador)" ;;
    es:files)  echo "Borrando archivos" ;;
    es:cancel) echo "No se ha borrado nada." ;;
    es:done)   echo "Listo, Zizi ya no está en este Mac." ;;
    es:kept)   echo "Los datos de la familia se han quedado en:" ;;
    es:root)   echo "No ejecutes la desinstalación con sudo; ya pedirá la contraseña ella misma." ;;
    nl:intro)  echo "Zizi wordt van deze Mac verwijderd: de diensten (Zizi, Hermes, Ollama, Wikipedia), de code en de hulpprogramma's." ;;
    nl:sure)   echo "Zizi echt verwijderen? [j/N]" ;;
    nl:data)   echo "Ook de gegevens van het gezin verwijderen (database, foto's, wachtwoorden, Wikipedia)? Zo niet, dan verplaats ik ze naar ${keep_to:-}. [j/N]" ;;
    nl:hermes) echo "Ook de Hermes-agent met zijn gesprekken verwijderen? Gebruikt u hem ook zonder Zizi, antwoord dan nee. [J/n]" ;;
    nl:models) echo "Ook de taalmodellen van Ollama en de spraakherkenning verwijderen (~40 GB)? Gebruikt u Ollama ook voor iets anders, antwoord dan nee. [J/n]" ;;
    nl:services) echo "Diensten worden gestopt (de Mac vraagt om het beheerderswachtwoord)" ;;
    nl:files)  echo "Bestanden worden verwijderd" ;;
    nl:cancel) echo "Er is niets verwijderd." ;;
    nl:done)   echo "Klaar, Zizi is van deze Mac verwijderd." ;;
    nl:kept)   echo "De gegevens van het gezin staan nu in:" ;;
    nl:root)   echo "Start het verwijderen niet met sudo; het vraagt zelf om het wachtwoord." ;;
    pt:intro)  echo "Desinstalar a Zizi deste Mac: os serviços (Zizi, Hermes, Ollama, Wikipédia), o código e os programas auxiliares." ;;
    pt:sure)   echo "Quer mesmo desinstalar a Zizi? [s/N]" ;;
    pt:data)   echo "Apagar também os dados da família (banco de dados, fotos, senhas, Wikipédia)? Se não, eu os movo para ${keep_to:-}. [s/N]" ;;
    pt:hermes) echo "Apagar também o agente Hermes com as conversas dele? Se você usa o Hermes sem a Zizi, responda não. [S/n]" ;;
    pt:models) echo "Apagar também os modelos de linguagem do Ollama e o reconhecimento de voz (~40 GB)? Se você usa o Ollama para outras coisas, responda não. [S/n]" ;;
    pt:services) echo "Parando os serviços (o Mac vai pedir a senha de administrador)" ;;
    pt:files)  echo "Apagando arquivos" ;;
    pt:cancel) echo "Nada foi apagado." ;;
    pt:done)   echo "Pronto, a Zizi foi removida deste Mac." ;;
    pt:kept)   echo "Os dados da família ficaram em:" ;;
    pt:root)   echo "Não rode a desinstalação com sudo; ela mesma pede a senha." ;;
    it:intro)  echo "Disinstallazione di Zizi da questo Mac: i servizi (Zizi, Hermes, Ollama, Wikipedia), il codice e i programmi di supporto." ;;
    it:sure)   echo "Disinstallare davvero Zizi? [s/N]" ;;
    it:data)   echo "Eliminare anche i dati della famiglia (database, foto, password, Wikipedia)? Se no, li sposto in ${keep_to:-}. [s/N]" ;;
    it:hermes) echo "Eliminare anche l'agente Hermes con le sue conversazioni? Se lo usate anche senza Zizi, rispondete no. [S/n]" ;;
    it:models) echo "Eliminare anche i modelli linguistici di Ollama e il riconoscimento vocale (~40 GB)? Se usate Ollama anche per altro, rispondete no. [S/n]" ;;
    it:services) echo "Arresto dei servizi (il Mac chiede la password di amministratore)" ;;
    it:files)  echo "Eliminazione dei file" ;;
    it:cancel) echo "Non è stato eliminato nulla." ;;
    it:done)   echo "Fatto, Zizi è stata rimossa da questo Mac." ;;
    it:kept)   echo "I dati della famiglia sono rimasti in:" ;;
    it:root)   echo "Non avviate la disinstallazione con sudo; la password la chiede da sola." ;;
    uk:intro)  echo "Видалення Zizi з цього Mac: служби (Zizi, Hermes, Ollama, Вікіпедія), код і допоміжні програми." ;;
    uk:sure)   echo "Справді видалити Zizi? [т/Н]" ;;
    uk:data)   echo "Видалити й дані родини (база даних, фото, паролі, Вікіпедія)? Якщо ні, я перенесу їх до ${keep_to:-}. [т/Н]" ;;
    uk:hermes) echo "Видалити й агента Hermes разом з його розмовами? Якщо ви користуєтеся ним і без Zizi, дайте відповідь «ні». [Т/н]" ;;
    uk:models) echo "Видалити й мовні моделі Ollama та розпізнавання мовлення (~40 ГБ)? Якщо ви користуєтеся Ollama ще для чогось, дайте відповідь «ні». [Т/н]" ;;
    uk:services) echo "Зупиняю служби (Mac попросить пароль адміністратора)" ;;
    uk:files)  echo "Видаляю файли" ;;
    uk:cancel) echo "Нічого не видалено." ;;
    uk:done)   echo "Готово, Zizi видалено з цього Mac." ;;
    uk:kept)   echo "Дані родини залишилися в:" ;;
    uk:root)   echo "Не запускайте видалення через sudo; пароль воно попросить саме." ;;
    sl:intro)  echo "Odstranitev Zizi s tega Maca: storitve (Zizi, Hermes, Ollama, Wikipedija), programska koda in pomožni programi." ;;
    sl:sure)   echo "Res odstranim Zizi? [d/N]" ;;
    sl:data)   echo "Izbrišem tudi podatke družine (baza, fotografije, gesla, Wikipedija)? Če ne, jih premaknem v ${keep_to:-}. [d/N]" ;;
    sl:hermes) echo "Izbrišem tudi agenta Hermes z njegovimi pogovori? Če ga uporabljate tudi brez Zizi, odgovorite ne. [D/n]" ;;
    sl:models) echo "Izbrišem tudi jezikovne modele Ollama in prepoznavanje govora (~40 GB)? Če Ollamo uporabljate tudi za kaj drugega, odgovorite ne. [D/n]" ;;
    sl:services) echo "Ustavljam storitve (Mac bo vprašal za skrbniško geslo)" ;;
    sl:files)  echo "Brišem datoteke" ;;
    sl:cancel) echo "Nič ni bilo izbrisano." ;;
    sl:done)   echo "Končano, Zizi je odstranjena s tega Maca." ;;
    sl:kept)   echo "Podatki družine so ostali v:" ;;
    sl:root)   echo "Odstranitve ne zaganjajte s sudo; geslo bo vprašala sama." ;;
    *:intro)   echo "Removing Zizi from this Mac: the services (Zizi, Hermes, Ollama, Wikipedia), the code and the helper programs." ;;
    *:sure)    echo "Really uninstall Zizi? [y/N]" ;;
    *:data)    echo "Also delete the family's data (database, photos, passwords, Wikipedia)? If not, I'll move it to ${keep_to:-}. [y/N]" ;;
    *:hermes)  echo "Also delete the Hermes agent and its conversations? If you use it without Zizi too, answer no. [Y/n]" ;;
    *:models)  echo "Also delete the Ollama language models and speech recognition (~40 GB)? If you use Ollama for other things, answer no. [Y/n]" ;;
    *:services) echo "Stopping the services (the Mac asks for the administrator password)" ;;
    *:files)   echo "Deleting files" ;;
    *:cancel)  echo "Nothing was deleted." ;;
    *:done)    echo "Done, Zizi is gone from this Mac." ;;
    *:kept)    echo "The family's data is now in:" ;;
    *:root)    echo "Don't run the uninstaller with sudo; it asks for the password itself." ;;
  esac
}

step() { printf '\n\033[1;38;5;173m▸ %s\033[0m\n' "$(t "$1")"; }
fail() { printf '\n\033[1;31m✗ %s\033[0m\n' "$*" >&2; exit 1; }
# Yes in Zizi's languages, as in the installer: a/y/j/s, Slovenian "da" (d), and Ukrainian "так" (т).
YES='^([aAyYjJsSdD]|т|Т)'
# ask_yes "question" default(y|n) override: the override when set (1 or a yes), otherwise the
# typed answer, otherwise the default; with no terminal to ask, the default.
ask_yes() {
  local answer=""
  if [[ -n "$3" ]]; then [[ "$3" == 1 || "$3" =~ $YES ]]; return; fi
  if ! printf '%s ' "$1" >/dev/tty 2>/dev/null; then [[ "$2" == y ]]; return; fi
  read -r answer </dev/tty || true
  if [[ -z "$answer" ]]; then [[ "$2" == y ]]; return; fi
  [[ "$answer" =~ $YES ]]
}
# Deletes only what lies inside the home folder, never the home folder itself.
gone() {
  local p
  for p in "$@"; do
    [[ -n "$p" && "$p" == "$HOME"/?* && "$p" != *..* ]] || continue
    rm -rf -- "$p"
  done
}
from_service() { plutil -extract "$2" raw "/Library/LaunchDaemons/$1.plist" 2>/dev/null || true; }

[[ "$(id -u)" != 0 ]] || fail "$(t root)"

# ---------- where this Zizi lives: as its services say, else the installer's defaults ----------
ZIZI_HOME="${ZIZI_HOME:-$(from_service sk.zizi.app WorkingDirectory)}"
ZIZI_HOME="${ZIZI_HOME:-$HOME/Zizi}"
ZIZI_DATA="${ZIZI_DATA:-$(from_service sk.zizi.app EnvironmentVariables.ZIZI_DATA)}"
ZIZI_DATA="${ZIZI_DATA:-$ZIZI_HOME/data}"
ollama_bin="$(from_service sk.zizi.ollama ProgramArguments.0)"
ZIZI_TOOLS="${ZIZI_TOOLS:-${ollama_bin%/ollama/current/ollama}}"
[[ "$ZIZI_TOOLS" == */* ]] || ZIZI_TOOLS="$HOME/opt"
HERMES_HOME="${HERMES_HOME:-$(from_service sk.zizi.hermes-gateway EnvironmentVariables.HERMES_HOME)}"
HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"
# A folder that is not Zizi's code (no zizi_core in it) is never deleted as if it were.
[[ ! -e "$ZIZI_HOME" || -d "$ZIZI_HOME/zizi_core" ]] || ZIZI_HOME=""

keep_to="$HOME/Zizi-data-$(date +%Y-%m-%d)"
n=2; while [[ -e "$keep_to" ]]; do keep_to="$HOME/Zizi-data-$(date +%Y-%m-%d)-$n"; n=$((n + 1)); done

# ---------- the questions, all before anything is touched ----------
printf '\n\033[1m%s\033[0m\n' "$(t intro)"
[[ -n "$ZIZI_HOME" ]] && printf '  %s\n' "$ZIZI_HOME"
if ! ask_yes "$(t sure)" n "${ZIZI_UNINSTALL:-}"; then
  printf '%s\n' "$(t cancel)"
  exit 0
fi
delete_data=0; [[ -d "$ZIZI_DATA" ]] && ask_yes "$(t data)" n "${ZIZI_DELETE_DATA:-}" && delete_data=1
delete_hermes=0; ask_yes "$(t hermes)" y "${ZIZI_DELETE_HERMES:-}" && delete_hermes=1
delete_models=0; ask_yes "$(t models)" y "${ZIZI_DELETE_MODELS:-}" && delete_models=1

# ---------- 1. services ----------
if [[ "${ZIZI_SKIP_SERVICES:-0}" != 1 ]]; then
  step services
  daemons=(/Library/LaunchDaemons/sk.zizi.*.plist)
  if (( ${#daemons[@]} )); then
    sudo -v
    for plist in "${daemons[@]}"; do
      label="$(basename "$plist" .plist)"
      sudo launchctl bootout "system/$label" 2>/dev/null || true
      sudo rm -f "$plist"
    done
  fi
  for plist in "$HOME"/Library/LaunchAgents/sk.zizi.*.plist; do
    launchctl bootout "gui/$(id -u)/$(basename "$plist" .plist)" 2>/dev/null || true
    rm -f "$plist"
  done
fi

# ---------- 2. files ----------
step files
kept=""
if [[ -d "$ZIZI_DATA" ]]; then
  if (( delete_data )); then
    gone "$ZIZI_DATA"
  elif [[ -n "$ZIZI_HOME" && "$ZIZI_DATA" == "$ZIZI_HOME"/* && "$ZIZI_DATA" == "$HOME"/?* ]]; then
    mv "$ZIZI_DATA" "$keep_to"
    kept="$keep_to"
  else
    kept="$ZIZI_DATA"        # it lives outside the code already and stays where it is
  fi
fi
gone "$ZIZI_HOME"
for tool in ollama uv whisper speaker lego frp; do gone "$ZIZI_TOOLS/$tool"; done
rmdir "$ZIZI_TOOLS" 2>/dev/null || true
for log in "$HOME"/Library/Logs/sk.zizi.*.log "$HOME/Library/Logs/ollama.log"; do gone "$log"; done
if (( delete_hermes )); then
  for bin in hermes hermes-acp hermes-agent; do
    # Only Hermes' own launchers (they point into its home), never another program's.
    [[ -f "$HOME/.local/bin/$bin" ]] && grep -q ".hermes" "$HOME/.local/bin/$bin" 2>/dev/null && gone "$HOME/.local/bin/$bin"
  done
  gone "$HERMES_HOME"
fi
if (( delete_models )); then
  gone "$HOME/.ollama" \
    "$HOME/.cache/huggingface/hub/models--mlx-community--whisper-large-v3-mlx" \
    "$HOME/.cache/huggingface/hub/models--NaiveNeuron--whisper-large-v3-sk"
fi

printf '\n\033[1;32m✓ %s\033[0m\n' "$(t done)"
[[ -n "$kept" ]] && printf '  %s %s\n' "$(t kept)" "$kept"
exit 0
