#!/bin/bash
# Zizi – installer (beta) for a Mac with Apple silicon.
#
#   curl -fsSL https://zizifamily.com/install.sh | bash
#
# What it does, in order (running it again continues or updates; nothing is deleted):
#   1. checks the Mac: Apple silicon, macOS 15+, memory, free disk; asks which Wikipedia
#      (languages, size, expert collections) and which voice languages the family wants
#   2. Zizi's code in ~/Zizi (git), its Python environment (uv, Python 3.14, requirements.txt)
#   3. Hermes Agent (its official installer, no service of its own) and ffmpeg, then fits it for Zizi
#   4. Ollama in ~/opt/ollama (checked against the release's checksum)
#   5. the services (asks once for the Mac's administrator password)
#   6. the voice (speech recognition and Piper voices) and the language models (~40 GB)
#   7. starts the Wikipedia download in the background (the nightly updater keeps it fresh)
#   8. opens Zizi in the browser with a one-time code: the first parent sets up the family there
#
# Settings for testing: ZIZI_HOME, ZIZI_SOURCE (git URL or folder), ZIZI_BRANCH, ZIZI_TOOLS,
# HERMES_HOME, ZIZI_SKIP_SERVICES=1, ZIZI_SKIP_MODELS=1, ZIZI_SKIP_HERMES=1, ZIZI_SKIP_VOICE=1,
# ZIZI_NO_OPEN=1. Answers without asking: ZIZI_WIKI="sk:maxi en:mini" (or "none"),
# ZIZI_PACKS="health home" (or "none"), ZIZI_VOICE="sk en".

set -euo pipefail

ZIZI_HOME="${ZIZI_HOME:-$HOME/Zizi}"
ZIZI_SOURCE="${ZIZI_SOURCE:-https://github.com/zizifamily/zizi.git}"
ZIZI_BRANCH="${ZIZI_BRANCH:-main}"
ZIZI_TOOLS="${ZIZI_TOOLS:-$HOME/opt}"
HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"
OLLAMA_VERSION="0.40.25"
MODELS="qwen4:35b-a3b-nvfp4 qwen3.5:4b"
NEED_GB_RAM=64
NEED_GB_DISK=60
export ZIZI_TOOLS HERMES_HOME

# ---------- texts in the Mac's language (English when Zizi does not speak it) ----------
LANG_FIRST="$(defaults read -g AppleLanguages 2>/dev/null | sed -n '2p' | tr -d ' ",' | cut -c1-2 || true)"
t() {
  case "$LANG_FIRST:$1" in
    de:start)  echo "Zizi wird installiert. Das dauert etwa eine Stunde, vor allem wegen des Herunterladens der Sprachmodelle." ;;
    de:check)  echo "Mac wird geprüft" ;;
    de:code)  echo "Zizis Programmcode" ;;
    de:python)  echo "Python-Umgebung" ;;
    de:hermes)  echo "Hermes-Agent" ;;
    de:ollama)  echo "Ollama" ;;
    de:services)  echo "Dienste (der Mac fragt nach dem Administratorpasswort)" ;;
    de:models)  echo "Sprachmodelle (~40 GB)" ;;
    de:done)  echo "Fertig! Zizi öffnet sich in Ihrem Browser. Falls nicht, öffnen Sie diese Adresse:" ;;
    de:arm)  echo "Zizi braucht einen Mac mit Apple-Chip (M1 oder neuer)." ;;
    de:macos)  echo "Zizi braucht macOS 15 oder neuer." ;;
    de:ram)  echo "Dieser Mac hat weniger als ${NEED_GB_RAM} GB Arbeitsspeicher; Zizi wird langsam sein oder das Modell passt nicht hinein. Trotzdem fortfahren? [j/N]" ;;
    de:disk)  echo "Zizi braucht mindestens ${NEED_GB_DISK} GB freien Speicherplatz." ;;
    de:root)  echo "Bitte starten Sie die Installation nicht mit sudo; sie fragt selbst nach dem Passwort." ;;
    de:git)  echo "Der Mac installiert gerade seine Entwicklerwerkzeuge (git). Führen Sie diesen Befehl erneut aus, sobald sie installiert sind." ;;
    de:merge) echo "Ihre eigenen Änderungen an Zizi passen nicht zur neuen Version. Zizi bleibt, wie sie war; bitten Sie Ihren eigenen Claude, sie zusammenzuführen." ;;
    de:wiki)  echo "Offline-Wikipedia: in welchen Sprachen? Geben Sie die Kürzel durch Leerzeichen getrennt ein (z. B. en de pl hu ro es sk cs) oder 0 für keine. Weitere können Sie später in den Einstellungen hinzufügen." ;;
    de:size)  echo "Größe – 1: mit Bildern, 2: ohne Bilder, 3: nur Artikelanfänge" ;;
    de:health)  echo "Fachsammlungen zu Gesundheit, Erster Hilfe und Notfällen (~16 GB)? [J/n]" ;;
    de:home)  echo "Sammlungen zu Reparaturen, Haushalt, Garten und Kochen (iFixit und mehr, ~12 GB)? [j/N]" ;;
    de:voice)  echo "Sprachfunktion: In welchen Sprachen wird die Familie mit Zizi sprechen? (sk cs en de pl hu ro es nl pt it uk sl)" ;;
    de:space)  echo "Diese Auswahl braucht etwa ${need_gb} GB; frei sind ${free_gb} GB. Wählen Sie weniger aus oder schaffen Sie Platz." ;;
    de:voicestep)  echo "Sprachfunktion (Spracherkennung und Zizis Stimme)" ;;
    de:wikistep)  echo "Wikipedia wird im Hintergrund heruntergeladen; Zizi nutzt sie, sobald sie vollständig ist." ;;
    de:setupdone)  echo "Zizi ist bereits eingerichtet; sie wird jetzt geöffnet." ;;
    pl:start)  echo "Instaluję Zizi. Potrwa to około godziny, głównie pobieranie modeli językowych." ;;
    pl:check)  echo "Sprawdzam Maca" ;;
    pl:code)  echo "Kod Zizi" ;;
    pl:python)  echo "Środowisko Pythona" ;;
    pl:hermes)  echo "Agent Hermes" ;;
    pl:ollama)  echo "Ollama" ;;
    pl:services)  echo "Usługi (Mac poprosi o hasło administratora)" ;;
    pl:models)  echo "Modele językowe (~40 GB)" ;;
    pl:done)  echo "Gotowe! Zizi otwiera się w przeglądarce. Jeśli nie, otwórzcie ten adres:" ;;
    pl:arm)  echo "Zizi potrzebuje Maca z procesorem Apple (M1 lub nowszym)." ;;
    pl:macos)  echo "Zizi potrzebuje systemu macOS 15 lub nowszego." ;;
    pl:ram)  echo "Ten Mac ma mniej niż ${NEED_GB_RAM} GB pamięci; Zizi będzie działać wolno albo model się nie zmieści. Kontynuować? [y/N]" ;;
    pl:disk)  echo "Zizi potrzebuje co najmniej ${NEED_GB_DISK} GB wolnego miejsca na dysku." ;;
    pl:root)  echo "Nie uruchamiajcie instalatora przez sudo; sam poprosi o hasło." ;;
    pl:git)  echo "Mac instaluje narzędzia deweloperskie (git). Po ich zainstalowaniu uruchomcie to polecenie ponownie." ;;
    pl:merge) echo "Wasze własne zmiany w Zizi nie pasują do nowej wersji. Zizi zostaje bez zmian; poproście własnego Claude'a o ich połączenie." ;;
    pl:wiki)  echo "Wikipedia offline: w jakich językach? Wpiszcie kody oddzielone spacjami (np. en de pl hu ro es sk cs) albo 0, jeśli żadnej. Kolejne języki można dodać później w Ustawieniach." ;;
    pl:size)  echo "Rozmiar – 1: z obrazkami, 2: bez obrazków, 3: tylko wstępy artykułów" ;;
    pl:health)  echo "Fachowe zbiory o zdrowiu, pierwszej pomocy i sytuacjach kryzysowych (po angielsku, ~16 GB)? [Y/n]" ;;
    pl:home)  echo "Zbiory o naprawach, domu, ogrodzie i gotowaniu (iFixit i inne, po angielsku, ~12 GB)? [y/N]" ;;
    pl:voice)  echo "Głos: w jakich językach rodzina będzie rozmawiać z Zizi? (sk cs en de pl hu ro es nl pt it uk sl)" ;;
    pl:space)  echo "Ten wybór wymaga około ${need_gb} GB; wolne jest ${free_gb} GB. Wybierzcie mniej albo zwolnijcie miejsce." ;;
    pl:voicestep)  echo "Głos (rozpoznawanie mowy i głos Zizi)" ;;
    pl:wikistep)  echo "Wikipedia pobiera się w tle; Zizi zacznie z niej korzystać, gdy pobieranie się zakończy." ;;
    pl:setupdone)  echo "Zizi jest już skonfigurowana; otwieram ją." ;;
    hu:start)  echo "Telepítem Zizit. Körülbelül egy órát vesz igénybe, főleg a nyelvi modellek letöltése miatt." ;;
    hu:check)  echo "A Mac ellenőrzése" ;;
    hu:code)  echo "Zizi kódja" ;;
    hu:python)  echo "Python-környezet" ;;
    hu:hermes)  echo "Hermes ügynök" ;;
    hu:ollama)  echo "Ollama" ;;
    hu:services)  echo "Szolgáltatások (a Mac kéri a rendszergazdai jelszót)" ;;
    hu:models)  echo "Nyelvi modellek (~40 GB)" ;;
    hu:done)  echo "Kész! Zizi megnyílik a böngészőben. Ha mégsem, nyissa meg ezt a címet:" ;;
    hu:arm)  echo "Zizihez Apple chipes Mac kell (M1 vagy újabb)." ;;
    hu:macos)  echo "Zizihez macOS 15 vagy újabb kell." ;;
    hu:ram)  echo "Ebben a Macben kevesebb mint ${NEED_GB_RAM} GB memória van; Zizi lassú lesz, vagy a modell nem fér el. Folytatja? [y/N]" ;;
    hu:disk)  echo "Zizinek legalább ${NEED_GB_DISK} GB szabad lemezterület kell." ;;
    hu:root)  echo "Ne a sudo paranccsal indítsa a telepítőt; a jelszót maga fogja kérni." ;;
    hu:git)  echo "A Mac most telepíti a fejlesztői eszközeit (git). Ha elkészült, futtassa újra ezt a parancsot." ;;
    hu:merge) echo "A saját módosításaik nem illeszkednek az új verzióhoz. Zizi változatlan marad; kérjék meg a saját Claude-jukat, hogy egyesítse őket." ;;
    hu:wiki)  echo "Offline Wikipédia: milyen nyelveken? Írja be a nyelvkódokat szóközzel elválasztva (pl. en de pl hu ro es sk cs), vagy 0-t, ha egyiket sem kéri. Később a Beállításokban továbbiakat is hozzáadhat." ;;
    hu:size)  echo "Méret – 1: képekkel, 2: képek nélkül, 3: csak a cikkek bevezetői" ;;
    hu:health)  echo "Szakmai gyűjtemények egészségről, elsősegélyről és vészhelyzetekről (~16 GB)? [Y/n]" ;;
    hu:home)  echo "Gyűjtemények javításról, háztartásról, kertről és főzésről (iFixit és mások, ~12 GB)? [y/N]" ;;
    hu:voice)  echo "Hang: milyen nyelveken beszél majd a család Zizivel? (sk cs en de pl hu ro es nl pt it uk sl)" ;;
    hu:space)  echo "Ehhez a választáshoz kb. ${need_gb} GB kell; ${free_gb} GB szabad. Válasszon kevesebbet, vagy szabadítson fel helyet." ;;
    hu:voicestep)  echo "Hang (beszédfelismerés és Zizi hangja)" ;;
    hu:wikistep)  echo "A Wikipédia a háttérben töltődik le; Zizi akkor kezdi használni, amikor elkészült." ;;
    hu:setupdone)  echo "Zizi már be van állítva; megnyitom." ;;
    ro:start)  echo "Se instalează Zizi. Durează cam o oră, mai ales din cauza descărcării modelelor de limbaj." ;;
    ro:services)  echo "Servicii (Mac-ul vă cere parola de administrator)" ;;
    ro:done)  echo "Gata! Zizi se deschide în browser. Dacă nu se deschide, deschideți această adresă:" ;;
    ro:arm)  echo "Zizi are nevoie de un Mac cu cip Apple (M1 sau mai nou)." ;;
    ro:macos)  echo "Zizi are nevoie de macOS 15 sau mai nou." ;;
    ro:ram)  echo "Acest Mac are mai puțin de ${NEED_GB_RAM} GB de memorie; Zizi va fi lentă sau modelul nu va încăpea. Continuați? [y/N]" ;;
    ro:disk)  echo "Zizi are nevoie de cel puțin ${NEED_GB_DISK} GB de spațiu liber pe disc." ;;
    ro:root)  echo "Nu rulați programul de instalare cu sudo; vă cere singur parola." ;;
    ro:git)  echo "Mac-ul își instalează instrumentele pentru dezvoltatori (git). Rulați din nou această comandă după ce s-au instalat." ;;
    ro:merge) echo "Modificările voastre proprii nu se potrivesc cu noua versiune. Zizi rămâne cum era; cereți-i propriului Claude să le combine." ;;
    ro:wiki)  echo "Wikipedia offline: în ce limbi? Scrieți codurile separate prin spații (de ex. en de pl hu ro es sk cs) sau 0 pentru niciuna. Puteți adăuga altele mai târziu în Setări." ;;
    ro:size)  echo "Mărime – 1: cu imagini, 2: fără imagini, 3: doar introducerile articolelor" ;;
    ro:health)  echo "Colecții de specialitate despre sănătate, prim ajutor și situații de urgență (~16 GB)? [Y/n]" ;;
    ro:home)  echo "Colecții despre reparații, casă, grădină și gătit (iFixit și altele, ~12 GB)? [y/N]" ;;
    ro:voice)  echo "Voce: în ce limbi va vorbi familia cu Zizi? (sk cs en de pl hu ro es nl pt it uk sl)" ;;
    ro:space)  echo "Această alegere are nevoie de aproximativ ${need_gb} GB; sunt liberi ${free_gb} GB. Alegeți mai puțin sau eliberați spațiu." ;;
    ro:voicestep)  echo "Voce (recunoașterea vorbirii și vocea lui Zizi)" ;;
    ro:wikistep)  echo "Wikipedia se descarcă în fundal; Zizi o folosește după ce descărcarea se termină." ;;
    ro:setupdone)  echo "Zizi este deja configurată; o deschid." ;;
    ro:check)  echo "Verific Mac-ul" ;;
    ro:code)  echo "Codul Zizi" ;;
    ro:python)  echo "Mediul Python" ;;
    ro:hermes)  echo "Agentul Hermes" ;;
    ro:ollama)  echo "Ollama" ;;
    ro:models)  echo "Modele de limbaj (~40 GB)" ;;
    es:start)  echo "Instalando Zizi. Tarda más o menos una hora, sobre todo en descargar los modelos de lenguaje." ;;
    es:check)  echo "Comprobando el Mac" ;;
    es:code)  echo "El código de Zizi" ;;
    es:python)  echo "Entorno de Python" ;;
    es:hermes)  echo "Agente Hermes" ;;
    es:ollama)  echo "Ollama" ;;
    es:services)  echo "Servicios (el Mac pide la contraseña de administrador)" ;;
    es:models)  echo "Modelos de lenguaje (~40 GB)" ;;
    es:done)  echo "¡Listo! Zizi se está abriendo en el navegador. Si no se abre, abre esta dirección:" ;;
    es:arm)  echo "Zizi necesita un Mac con chip de Apple (M1 o posterior)." ;;
    es:macos)  echo "Zizi necesita macOS 15 o posterior." ;;
    es:ram)  echo "Este Mac tiene menos de ${NEED_GB_RAM} GB de memoria; Zizi irá lenta o el modelo no cabrá. ¿Continuar? [y/N]" ;;
    es:disk)  echo "Zizi necesita al menos ${NEED_GB_DISK} GB de espacio libre en el disco." ;;
    es:root)  echo "No ejecutes el instalador con sudo; ya pedirá la contraseña él mismo." ;;
    es:git)  echo "El Mac está instalando sus herramientas para desarrolladores (git). Cuando terminen de instalarse, vuelve a ejecutar este comando." ;;
    es:merge) echo "Sus propios cambios en Zizi no encajan con la nueva versión. Zizi se queda como estaba; pidan a su propio Claude que los combine." ;;
    es:wiki)  echo "Wikipedia sin conexión: ¿en qué idiomas? Escribe los códigos separados por espacios (p. ej. en de pl hu ro es sk cs), o 0 para ninguno. Puedes añadir más después en Ajustes." ;;
    es:size)  echo "Tamaño – 1: con imágenes, 2: sin imágenes, 3: solo la introducción de los artículos" ;;
    es:health)  echo "¿Colecciones especializadas de salud, primeros auxilios y emergencias (~16 GB)? [Y/n]" ;;
    es:home)  echo "¿Colecciones de reparaciones, hogar, jardín y cocina (iFixit y más, ~12 GB)? [y/N]" ;;
    es:voice)  echo "Voz: ¿en qué idiomas hablará la familia con Zizi? (sk cs en de pl hu ro es nl pt it uk sl)" ;;
    es:space)  echo "Esta selección necesita unos ${need_gb} GB; hay ${free_gb} GB libres. Elige menos o libera espacio." ;;
    es:voicestep)  echo "Voz (reconocimiento de voz y la voz de Zizi)" ;;
    es:wikistep)  echo "La Wikipedia se está descargando en segundo plano; Zizi la usará en cuanto termine." ;;
    es:setupdone)  echo "Zizi ya está configurada; abriéndola." ;;
    nl:start)  echo "Zizi wordt geïnstalleerd. Dat duurt ongeveer een uur, vooral door het downloaden van de taalmodellen." ;;
    nl:check)  echo "De Mac wordt gecontroleerd" ;;
    nl:code)  echo "De code van Zizi" ;;
    nl:python)  echo "Python-omgeving" ;;
    nl:hermes)  echo "Hermes-agent" ;;
    nl:ollama)  echo "Ollama" ;;
    nl:services)  echo "Diensten (de Mac vraagt om het beheerderswachtwoord)" ;;
    nl:models)  echo "Taalmodellen (~40 GB)" ;;
    nl:done)  echo "Klaar! Zizi opent in uw browser. Gebeurt dat niet, open dan dit adres:" ;;
    nl:arm)  echo "Zizi heeft een Mac met Apple-chip nodig (M1 of nieuwer)." ;;
    nl:macos)  echo "Zizi heeft macOS 15 of nieuwer nodig." ;;
    nl:ram)  echo "Deze Mac heeft minder dan ${NEED_GB_RAM} GB geheugen; Zizi wordt traag of het model past er niet in. Toch doorgaan? [j/N]" ;;
    nl:disk)  echo "Zizi heeft minstens ${NEED_GB_DISK} GB vrije schijfruimte nodig." ;;
    nl:root)  echo "Start de installatie niet met sudo; ze vraagt zelf om het wachtwoord." ;;
    nl:git)  echo "De Mac installeert nu zijn ontwikkelaarstools (git). Voer deze opdracht opnieuw uit zodra ze geïnstalleerd zijn." ;;
    nl:merge) echo "Uw eigen wijzigingen aan Zizi passen niet bij de nieuwe versie. Zizi blijft zoals ze was; vraag uw eigen Claude om ze samen te voegen." ;;
    nl:wiki)  echo "Offline Wikipedia: in welke talen? Typ de codes gescheiden door spaties (bijv. nl en de sk cs), of 0 voor geen. Later kunt u er meer toevoegen in Instellingen." ;;
    nl:size)  echo "Grootte – 1: met afbeeldingen, 2: zonder afbeeldingen, 3: alleen de inleidingen van artikelen" ;;
    nl:health)  echo "Vakcollecties over gezondheid, eerste hulp en noodsituaties (in het Engels, ~16 GB)? [J/n]" ;;
    nl:home)  echo "Collecties over reparaties, huishouden, tuin en koken (iFixit en meer, in het Engels, ~12 GB)? [j/N]" ;;
    nl:voice)  echo "Spraak: in welke talen praat het gezin met Zizi? (sk cs en de pl hu ro es nl pt it uk sl)" ;;
    nl:space)  echo "Deze keuze heeft ongeveer ${need_gb} GB nodig; er is ${free_gb} GB vrij. Kies minder of maak ruimte vrij." ;;
    nl:voicestep)  echo "Spraak (spraakherkenning en de stem van Zizi)" ;;
    nl:wikistep)  echo "Wikipedia wordt op de achtergrond gedownload; Zizi gebruikt haar zodra die klaar is." ;;
    nl:setupdone)  echo "Zizi is al ingesteld; ze wordt nu geopend." ;;
    pt:start)  echo "Instalando a Zizi. Leva cerca de uma hora, principalmente para baixar os modelos de linguagem." ;;
    pt:check)  echo "Verificando o Mac" ;;
    pt:code)  echo "O código da Zizi" ;;
    pt:python)  echo "Ambiente Python" ;;
    pt:hermes)  echo "Agente Hermes" ;;
    pt:ollama)  echo "Ollama" ;;
    pt:services)  echo "Serviços (o Mac pede a senha de administrador)" ;;
    pt:models)  echo "Modelos de linguagem (~40 GB)" ;;
    pt:done)  echo "Pronto! A Zizi está abrindo no navegador. Se não abrir, abra este endereço:" ;;
    pt:arm)  echo "A Zizi precisa de um Mac com chip Apple (M1 ou mais recente)." ;;
    pt:macos)  echo "A Zizi precisa do macOS 15 ou mais recente." ;;
    pt:ram)  echo "Este Mac tem menos de ${NEED_GB_RAM} GB de memória; a Zizi vai ficar lenta ou o modelo não vai caber. Continuar mesmo assim? [s/N]" ;;
    pt:disk)  echo "A Zizi precisa de pelo menos ${NEED_GB_DISK} GB de espaço livre no disco." ;;
    pt:root)  echo "Não rode o instalador com sudo; ele mesmo pede a senha." ;;
    pt:git)  echo "O Mac está instalando as ferramentas de desenvolvedor (git). Quando terminar, rode este comando de novo." ;;
    pt:merge) echo "As alterações que vocês fizeram na Zizi não combinam com a nova versão. A Zizi fica como estava; peçam ao seu próprio Claude para juntá-las." ;;
    pt:wiki)  echo "Wikipédia offline: em quais idiomas? Digite os códigos separados por espaço (ex.: pt en es sk cs), ou 0 para nenhum. Dá para adicionar outros depois em Ajustes." ;;
    pt:size)  echo "Tamanho – 1: com imagens, 2: sem imagens, 3: só a introdução dos artigos" ;;
    pt:health)  echo "Coleções especializadas sobre saúde, primeiros socorros e emergências (em inglês, ~16 GB)? [S/n]" ;;
    pt:home)  echo "Coleções sobre consertos, casa, jardim e cozinha (iFixit e outras, em inglês, ~12 GB)? [s/N]" ;;
    pt:voice)  echo "Voz: em quais idiomas a família vai conversar com a Zizi? (sk cs en de pl hu ro es nl pt it uk sl)" ;;
    pt:space)  echo "Esta escolha precisa de cerca de ${need_gb} GB; há ${free_gb} GB livres. Escolha menos ou libere espaço." ;;
    pt:voicestep)  echo "Voz (reconhecimento de fala e a voz da Zizi)" ;;
    pt:wikistep)  echo "A Wikipédia está sendo baixada em segundo plano; a Zizi vai usá-la assim que terminar." ;;
    pt:setupdone)  echo "A Zizi já está configurada; abrindo." ;;
    it:start)  echo "Installazione di Zizi in corso. Ci vuole circa un'ora, soprattutto per scaricare i modelli linguistici." ;;
    it:check)  echo "Controllo del Mac" ;;
    it:code)  echo "Il codice di Zizi" ;;
    it:python)  echo "Ambiente Python" ;;
    it:hermes)  echo "Agente Hermes" ;;
    it:ollama)  echo "Ollama" ;;
    it:services)  echo "Servizi (il Mac chiede la password di amministratore)" ;;
    it:models)  echo "Modelli linguistici (~40 GB)" ;;
    it:done)  echo "Fatto! Zizi si sta aprendo nel browser. Se non si apre, aprite questo indirizzo:" ;;
    it:arm)  echo "Zizi ha bisogno di un Mac con chip Apple (M1 o successivo)." ;;
    it:macos)  echo "Zizi ha bisogno di macOS 15 o successivo." ;;
    it:ram)  echo "Questo Mac ha meno di ${NEED_GB_RAM} GB di memoria; Zizi sarà lenta o il modello non ci starà. Continuare comunque? [s/N]" ;;
    it:disk)  echo "Zizi ha bisogno di almeno ${NEED_GB_DISK} GB di spazio libero sul disco." ;;
    it:root)  echo "Non avviate l'installazione con sudo; la password la chiede da sola." ;;
    it:git)  echo "Il Mac sta installando gli strumenti per sviluppatori (git). Quando sono installati, eseguite di nuovo questo comando." ;;
    it:merge) echo "Le vostre modifiche a Zizi non si adattano alla nuova versione. Zizi resta com'era; chiedete al vostro Claude di unirle." ;;
    it:wiki)  echo "Wikipedia offline: in quali lingue? Scrivete i codici separati da spazi (ad es. it en de sk cs), oppure 0 per nessuna. Altre lingue si possono aggiungere più tardi nelle Impostazioni." ;;
    it:size)  echo "Dimensione – 1: con immagini, 2: senza immagini, 3: solo le introduzioni degli articoli" ;;
    it:health)  echo "Raccolte specialistiche su salute, primo soccorso ed emergenze (in inglese, ~16 GB)? [S/n]" ;;
    it:home)  echo "Raccolte su riparazioni, casa, giardino e cucina (iFixit e altre, in inglese, ~12 GB)? [s/N]" ;;
    it:voice)  echo "Voce: in quali lingue la famiglia parlerà con Zizi? (sk cs en de pl hu ro es nl pt it uk sl)" ;;
    it:space)  echo "Questa scelta richiede circa ${need_gb} GB; ne sono liberi ${free_gb} GB. Scegliete meno o liberate spazio." ;;
    it:voicestep)  echo "Voce (riconoscimento vocale e la voce di Zizi)" ;;
    it:wikistep)  echo "Wikipedia si sta scaricando in background; Zizi la userà appena il download sarà finito." ;;
    it:setupdone)  echo "Zizi è già configurata; la apro." ;;
    uk:start)  echo "Встановлюю Zizi. Це триває близько години, здебільшого через завантаження мовних моделей." ;;
    uk:check)  echo "Перевіряю Mac" ;;
    uk:code)  echo "Код Zizi" ;;
    uk:python)  echo "Середовище Python" ;;
    uk:hermes)  echo "Агент Hermes" ;;
    uk:ollama)  echo "Ollama" ;;
    uk:services)  echo "Служби (Mac попросить пароль адміністратора)" ;;
    uk:models)  echo "Мовні моделі (~40 ГБ)" ;;
    uk:done)  echo "Готово! Zizi відкривається у браузері. Якщо ні, відкрийте цю адресу:" ;;
    uk:arm)  echo "Zizi потрібен Mac із чипом Apple (M1 або новіший)." ;;
    uk:macos)  echo "Zizi потрібна macOS 15 або новіша." ;;
    uk:ram)  echo "У цього Mac менше ніж ${NEED_GB_RAM} ГБ пам'яті; Zizi працюватиме повільно або модель не поміститься. Усе одно продовжити? [т/Н]" ;;
    uk:disk)  echo "Zizi потрібно щонайменше ${NEED_GB_DISK} ГБ вільного місця на диску." ;;
    uk:root)  echo "Не запускайте встановлення через sudo; пароль воно попросить саме." ;;
    uk:git)  echo "Mac встановлює інструменти розробника (git). Коли вони встановляться, запустіть цю команду ще раз." ;;
    uk:merge) echo "Ваші власні зміни в Zizi не пасують до нової версії. Zizi лишається такою, як була; попросіть свого Claude їх об'єднати." ;;
    uk:wiki)  echo "Вікіпедія офлайн: якими мовами? Введіть коди через пробіл (напр. uk en sk cs pl), або 0, якщо не потрібно. Інші мови можна додати пізніше в Налаштуваннях." ;;
    uk:size)  echo "Розмір – 1: із зображеннями, 2: без зображень, 3: лише вступи статей" ;;
    uk:health)  echo "Фахові збірки про здоров'я, першу допомогу та надзвичайні ситуації (англійською, ~16 ГБ)? [Т/н]" ;;
    uk:home)  echo "Збірки про ремонт, дім, сад і кулінарію (iFixit та інші, англійською, ~12 ГБ)? [т/Н]" ;;
    uk:voice)  echo "Голос: якими мовами родина розмовлятиме з Zizi? (sk cs en de pl hu ro es nl pt it uk sl)" ;;
    uk:space)  echo "Для цього вибору потрібно близько ${need_gb} ГБ; вільно ${free_gb} ГБ. Виберіть менше або звільніть місце." ;;
    uk:voicestep)  echo "Голос (розпізнавання мовлення і голос Zizi)" ;;
    uk:wikistep)  echo "Вікіпедія завантажується у фоновому режимі; Zizi почне нею користуватися, щойно завантаження завершиться." ;;
    uk:setupdone)  echo "Zizi вже налаштована; відкриваю її." ;;
    sl:start)  echo "Nameščam Zizi. Trajalo bo približno eno uro, večino časa se prenašajo jezikovni modeli." ;;
    sl:check)  echo "Preverjam Mac" ;;
    sl:code)  echo "Programska koda Zizi" ;;
    sl:python)  echo "Okolje Python" ;;
    sl:hermes)  echo "Agent Hermes" ;;
    sl:ollama)  echo "Ollama" ;;
    sl:services)  echo "Storitve (Mac bo vprašal za skrbniško geslo)" ;;
    sl:models)  echo "Jezikovni modeli (~40 GB)" ;;
    sl:done)  echo "Končano! Zizi se odpira v brskalniku. Če se ne, odprite ta naslov:" ;;
    sl:arm)  echo "Zizi potrebuje Mac s čipom Apple (M1 ali novejši)." ;;
    sl:macos)  echo "Zizi potrebuje macOS 15 ali novejši." ;;
    sl:ram)  echo "Ta Mac ima manj kot ${NEED_GB_RAM} GB pomnilnika; Zizi bo počasna ali pa model ne bo šel v pomnilnik. Vseeno nadaljujem? [d/N]" ;;
    sl:disk)  echo "Zizi potrebuje vsaj ${NEED_GB_DISK} GB prostora na disku." ;;
    sl:root)  echo "Namestitve ne zaganjajte s sudo; geslo bo vprašala sama." ;;
    sl:git)  echo "Mac namešča orodja za razvijalce (git). Ko bodo nameščena, ta ukaz zaženite še enkrat." ;;
    sl:merge) echo "Vaše lastne spremembe Zizi se ne ujemajo z novo različico. Zizi ostaja takšna, kot je bila; prosite svojega Claude, naj jih združi." ;;
    sl:wiki)  echo "Wikipedija brez povezave: v katerih jezikih? Vpišite kode, ločene s presledkom (npr. sl en de hr), ali 0, če je ne želite. Druge jezike lahko dodate pozneje v Nastavitvah." ;;
    sl:size)  echo "Velikost – 1: s slikami, 2: brez slik, 3: samo uvodi člankov" ;;
    sl:health)  echo "Strokovne zbirke o zdravju, prvi pomoči in nesrečah (v angleščini, ~16 GB)? [D/n]" ;;
    sl:home)  echo "Zbirke o popravilih, gospodinjstvu, vrtu in kuhanju (iFixit in druge, v angleščini, ~12 GB)? [d/N]" ;;
    sl:voice)  echo "Glas: v katerih jezikih se bo družina pogovarjala z Zizi? (sk cs en de pl hu ro es nl pt it uk sl)" ;;
    sl:space)  echo "Ta izbira potrebuje približno ${need_gb} GB; prostih je ${free_gb} GB. Izberite manj ali sprostite prostor." ;;
    sl:voicestep)  echo "Glas (prepoznavanje govora in glas Zizi)" ;;
    sl:wikistep)  echo "Wikipedija se prenaša v ozadju; Zizi jo bo začela uporabljati, ko bo prenos končan." ;;
    sl:setupdone)  echo "Zizi je že nastavljena; odpiram jo." ;;
    sk:start)    echo "Inštalujem Zizi. Potrvá to asi hodinu, väčšinu času sa sťahujú jazykové modely." ;;
    cs:start)    echo "Instaluji Zizi. Potrvá to asi hodinu, většinu času se stahují jazykové modely." ;;
    *:start)     echo "Installing Zizi. It takes about an hour, mostly downloading the language models." ;;
    sk:check)    echo "Kontrolujem Mac" ;;           cs:check) echo "Kontroluji Mac" ;;         *:check) echo "Checking the Mac" ;;
    sk:code)     echo "Kód Zizi" ;;                  cs:code) echo "Kód Zizi" ;;                *:code) echo "Zizi's code" ;;
    sk:python)   echo "Prostredie Pythonu" ;;        cs:python) echo "Prostředí Pythonu" ;;     *:python) echo "Python environment" ;;
    sk:hermes)   echo "Agent Hermes" ;;              cs:hermes) echo "Agent Hermes" ;;          *:hermes) echo "Hermes Agent" ;;
    sk:ollama)   echo "Ollama" ;;                    cs:ollama) echo "Ollama" ;;                *:ollama) echo "Ollama" ;;
    sk:services) echo "Služby (Mac sa spýta na heslo správcu)" ;;
    cs:services) echo "Služby (Mac se zeptá na heslo správce)" ;;
    *:services)  echo "Services (the Mac asks for the administrator password)" ;;
    sk:models)   echo "Jazykové modely (~40 GB)" ;;  cs:models) echo "Jazykové modely (~40 GB)" ;; *:models) echo "Language models (~40 GB)" ;;
    sk:done)     echo "Hotovo! Zizi sa otvára v prehliadači. Ak nie, otvor túto adresu:" ;;
    cs:done)     echo "Hotovo! Zizi se otevírá v prohlížeči. Pokud ne, otevři tuto adresu:" ;;
    *:done)      echo "Done! Zizi is opening in your browser. If it doesn't, open this address:" ;;
    sk:arm)      echo "Zizi potrebuje Mac s čipom Apple (M1 alebo novší)." ;;
    cs:arm)      echo "Zizi potřebuje Mac s čipem Apple (M1 nebo novější)." ;;
    *:arm)       echo "Zizi needs a Mac with Apple silicon (M1 or newer)." ;;
    sk:macos)    echo "Zizi potrebuje macOS 15 alebo novší." ;;
    cs:macos)    echo "Zizi potřebuje macOS 15 nebo novější." ;;
    *:macos)     echo "Zizi needs macOS 15 or newer." ;;
    sk:ram)      echo "Tento Mac má menej ako ${NEED_GB_RAM} GB pamäte; Zizi bude pomalá alebo sa model nezmestí. Pokračovať? [a/N]" ;;
    cs:ram)      echo "Tento Mac má méně než ${NEED_GB_RAM} GB paměti; Zizi bude pomalá nebo se model nevejde. Pokračovat? [a/N]" ;;
    *:ram)       echo "This Mac has less than ${NEED_GB_RAM} GB of memory; Zizi will be slow or the model won't fit. Continue? [y/N]" ;;
    sk:disk)     echo "Na disku treba aspoň ${NEED_GB_DISK} GB voľného miesta." ;;
    cs:disk)     echo "Na disku je potřeba aspoň ${NEED_GB_DISK} GB volného místa." ;;
    *:disk)      echo "Zizi needs at least ${NEED_GB_DISK} GB of free disk space." ;;
    sk:root)     echo "Nespúšťaj inštaláciu cez sudo; o heslo sa spýta sama." ;;
    cs:root)     echo "Nespouštěj instalaci přes sudo; o heslo se zeptá sama." ;;
    *:root)      echo "Don't run the installer with sudo; it asks for the password itself." ;;
    sk:git)      echo "Mac doinštaluje vývojárske nástroje (git). Po ich inštalácii spusti tento príkaz znova." ;;
    sk:merge)     echo "Vaše vlastné úpravy Zizi nesedia s novou verziou. Zizi ostáva, ako bola; požiadajte vlastného Clauda, nech ich zlúči." ;;
    cs:git)      echo "Mac doinstaluje vývojářské nástroje (git). Po jejich instalaci spusť tento příkaz znovu." ;;
    cs:merge)     echo "Vaše vlastní úpravy Zizi nesedí s novou verzí. Zizi zůstává, jak byla; požádejte vlastního Clauda, ať je sloučí." ;;
    *:git)       echo "The Mac is installing its developer tools (git). Run this command again once they're installed." ;;
    *:merge)      echo "Your own changes to Zizi do not fit the new version. Zizi stays as it was; ask your own Claude to merge them." ;;
    sk:wiki)     echo "Wikipédia offline: v ktorých jazykoch? Napíš skratky oddelené medzerou (napr. sk en de pl hu ro es cs), alebo 0 pre žiadnu. Ďalšie jazyky pridáš neskôr v Nastaveniach." ;;
    cs:wiki)     echo "Wikipedie offline: v jakých jazycích? Napiš zkratky oddělené mezerou (např. cs en sk de pl hu ro es), nebo 0 pro žádnou. Další jazyky přidáš později v Nastavení." ;;
    *:wiki)      echo "Offline Wikipedia: which languages? Type codes separated by spaces (e.g. en de pl hu ro es sk cs), or 0 for none. You can add more later in Settings." ;;
    sk:size)     echo "Veľkosť – 1: s obrázkami, 2: bez obrázkov, 3: len úvody článkov" ;;
    cs:size)     echo "Velikost – 1: s obrázky, 2: bez obrázků, 3: jen úvody článků" ;;
    *:size)      echo "Size – 1: with pictures, 2: without pictures, 3: article intros only" ;;
    sk:health)   echo "Odborné zbierky o zdraví, prvej pomoci a krízových situáciách (po anglicky, ~16 GB)? [A/n]" ;;
    cs:health)   echo "Odborné sbírky o zdraví, první pomoci a krizových situacích (anglicky, ~16 GB)? [A/n]" ;;
    *:health)    echo "Expert collections on health, first aid and emergencies (~16 GB)? [Y/n]" ;;
    sk:home)     echo "Zbierky o opravách, domácnosti, záhrade a varení (iFixit a ďalšie, po anglicky, ~12 GB)? [a/N]" ;;
    cs:home)     echo "Sbírky o opravách, domácnosti, zahradě a vaření (iFixit a další, anglicky, ~12 GB)? [a/N]" ;;
    *:home)      echo "Collections on repairs, home, garden and cooking (iFixit and more, ~12 GB)? [y/N]" ;;
    sk:voice)    echo "Hlas: v ktorých jazykoch sa bude so Zizi rozprávať? (sk cs en de pl hu ro es nl pt it uk sl)" ;;
    cs:voice)    echo "Hlas: v jakých jazycích se bude se Zizi mluvit? (sk cs en de pl hu ro es nl pt it uk sl)" ;;
    *:voice)     echo "Voice: which languages will the family speak with Zizi? (sk cs en de pl hu ro es nl pt it uk sl)" ;;
    sk:space)    echo "Na tento výber treba asi ${need_gb} GB, voľných je ${free_gb} GB. Vyber menej alebo uvoľni miesto." ;;
    cs:space)    echo "Na tento výběr je potřeba asi ${need_gb} GB, volných je ${free_gb} GB. Vyber méně nebo uvolni místo." ;;
    *:space)     echo "This choice needs about ${need_gb} GB; ${free_gb} GB are free. Choose less or free up space." ;;
    sk:voicestep) echo "Hlas (rozpoznávanie reči a hlas Zizi)" ;;
    cs:voicestep) echo "Hlas (rozpoznávání řeči a hlas Zizi)" ;;
    *:voicestep) echo "Voice (speech recognition and Zizi's voice)" ;;
    sk:wikistep) echo "Wikipédia sa sťahuje na pozadí; Zizi ju začne používať, keď bude stiahnutá." ;;
    cs:wikistep) echo "Wikipedie se stahuje na pozadí; Zizi ji začne používat, až bude stažená." ;;
    *:wikistep)  echo "Wikipedia is downloading in the background; Zizi uses it once it's complete." ;;
    sk:setupdone) echo "Zizi už je nastavená; otváram ju." ;;
    cs:setupdone) echo "Zizi už je nastavená; otevírám ji." ;;
    *:setupdone) echo "Zizi is already set up; opening it." ;;
  esac
}

step() { printf '\n\033[1;38;5;173m▸ %s\033[0m\n' "$(t "$1")"; }
fail() { printf '\n\033[1;31m✗ %s\033[0m\n' "$*" >&2; exit 1; }
# Yes in Zizi's languages: a/y/j/s, Slovenian "da" (d), and Ukrainian "так" (т). Cyrillic as whole letters, not in a
# bracket: in a byte locale a bracket with "т" would also take "ні" (both start with the same byte).
YES='^([aAyYjJsSdD]|т|Т)'
ask_yes() { local answer; read -r answer </dev/tty || true; [[ "$answer" =~ $YES ]]; }
# ask "question" default: the typed answer, or the default when nothing is typed or there is no terminal.
ask() {
  local answer=""
  printf '%s [%s] ' "$1" "$2" >/dev/tty 2>/dev/null || { echo "$2"; return; }
  read -r answer </dev/tty || true
  echo "${answer:-$2}"
}
# Approximate sizes in GB (Kiwix, 2026): Wikipedia per language and size, and the two packs.
wiki_gb() {
  case "$1" in
    sk:maxi) echo 4 ;; sk:nopic) echo 2 ;; sk:mini) echo 1 ;;
    cs:maxi) echo 10 ;; cs:nopic) echo 4 ;; cs:mini) echo 1 ;;
    en:maxi) echo 120 ;; en:nopic) echo 50 ;; en:mini) echo 13 ;;
    de:maxi) echo 47 ;; de:nopic) echo 19 ;; de:mini) echo 6 ;;
    pl:maxi) echo 18 ;; pl:nopic) echo 8 ;; pl:mini) echo 2 ;;
    hu:maxi) echo 11 ;; hu:nopic) echo 4 ;; hu:mini) echo 1 ;;
    ro:maxi) echo 10 ;; ro:nopic) echo 4 ;; ro:mini) echo 1 ;;
    es:maxi) echo 34 ;; es:nopic) echo 12 ;; es:mini) echo 4 ;;
    nl:maxi) echo 22 ;; nl:nopic) echo 6 ;; nl:mini) echo 3 ;;
    pt:maxi) echo 19 ;; pt:nopic) echo 7 ;; pt:mini) echo 2 ;;
    it:maxi) echo 25 ;; it:nopic) echo 10 ;; it:mini) echo 4 ;;
    uk:maxi) echo 26 ;; uk:nopic) echo 10 ;; uk:mini) echo 5 ;;
    sl:maxi) echo 4 ;; sl:nopic) echo 2 ;; sl:mini) echo 1 ;;
    *) echo 10 ;;
  esac
}

printf '\n\033[1m%s\033[0m\n' "$(t start)"

# ---------- 1. the Mac ----------
step check
[[ "$(id -u)" != 0 ]] || fail "$(t root)"
[[ "$(uname -s)" == Darwin && "$(uname -m)" == arm64 ]] || fail "$(t arm)"
[[ "$(sw_vers -productVersion | cut -d. -f1)" -ge 15 ]] || fail "$(t macos)"
ram_gb=$(( $(sysctl -n hw.memsize) / 1073741824 ))
if (( ram_gb < NEED_GB_RAM )); then
  printf '%s ' "$(t ram)"; ask_yes || exit 1
fi
mkdir -p "$ZIZI_TOOLS"
free_gb=$(df -g "$ZIZI_TOOLS" | awk 'NR==2 {print $4}')
(( free_gb >= NEED_GB_DISK )) || fail "$(t disk)"

# What the family wants: Wikipedia languages and sizes, expert collections, voice languages.
own="$LANG_FIRST"; [[ "$own" =~ ^(sk|cs|de|pl|hu|ro|es|nl|pt|it|uk|sl)$ ]] || own=en
wiki_default="$own en"; [[ "$own" == en ]] && wiki_default="en"
tty=0; { : >/dev/tty; } 2>/dev/null && tty=1
while true; do
  if [[ -n "${ZIZI_WIKI:-}" ]]; then
    wiki="$ZIZI_WIKI"
  else
    wiki=""
    langs="$(ask "$(t wiki)" "$wiki_default" | tr 'A-Z,' 'a-z ')"
    if [[ "$langs" != 0 ]]; then
      for lang in $langs; do
        [[ "$lang" =~ ^[a-z]{2,3}(-[a-z]+)*$ ]] || continue
        default=1; [[ "$lang" == en || "$lang" == de || "$lang" == es ]] && default=3
        case "$(ask "$lang – $(t size)" "$default")" in 2) size=nopic ;; 3) size=mini ;; *) size=maxi ;; esac
        wiki="$wiki $lang:$size"
      done
    fi
  fi
  [[ "$wiki" == none ]] && wiki=""
  if [[ -n "${ZIZI_PACKS:-}" ]]; then
    packs="$ZIZI_PACKS"; [[ "$packs" == none ]] && packs=""
  else
    packs=""
    [[ "$(ask "$(t health)" a)" =~ $YES ]] && packs="health"
    [[ "$(ask "$(t home)" n)" =~ $YES ]] && packs="$packs home"
  fi
  voice="${ZIZI_VOICE:-$(ask "$(t voice)" "$own")}"
  voice="$(echo "$voice" | tr 'A-Z,' 'a-z ')"
  need_gb=$NEED_GB_DISK
  for item in $wiki; do need_gb=$(( need_gb + $(wiki_gb "$item") )); done
  [[ " $packs " == *" health "* ]] && need_gb=$(( need_gb + 16 ))
  [[ " $packs " == *" home "* ]] && need_gb=$(( need_gb + 12 ))
  (( free_gb >= need_gb )) && break
  [[ -z "${ZIZI_WIKI:-}${ZIZI_PACKS:-}" ]] && (( tty )) || fail "$(t space)"
  printf '%s\n' "$(t space)" >/dev/tty
done
if ! xcode-select -p >/dev/null 2>&1; then
  xcode-select --install >/dev/null 2>&1 || true
  fail "$(t git)"
fi

# ---------- 2. code and Python ----------
step code
if [[ -d "$ZIZI_HOME/.git" ]]; then
  git -C "$ZIZI_HOME" fetch --quiet origin "$ZIZI_BRANCH"
  # If the public history was rewritten (private details taken out of old commits), this Zizi
  # moves, with any own changes, onto the rewritten twin of its newest commit (same date and title).
  old= new=
  while read -r commit key; do
    twin=$(git -C "$ZIZI_HOME" log --format='%H %at %s' FETCH_HEAD | awk -v k="$key" '{c=$1; $1=""} substr($0,2)==k {print c; exit}')
    [[ -n "$twin" ]] && { old=$commit; new=$twin; break; }
  done < <(git -C "$ZIZI_HOME" log --format='%H %at %s' HEAD)
  if [[ -n "$new" && "$new" != "$old" ]]; then
    git -C "$ZIZI_HOME" -c user.name=Zizi -c user.email=zizi@localhost rebase --quiet --onto "$new" "$old" || { git -C "$ZIZI_HOME" rebase --abort; fail "$(t merge)"; }
  fi
  git -C "$ZIZI_HOME" merge --ff-only --quiet FETCH_HEAD || git -C "$ZIZI_HOME" -c user.name=Zizi -c user.email=zizi@localhost merge --quiet --no-edit FETCH_HEAD
else
  git clone --quiet --branch "$ZIZI_BRANCH" "$ZIZI_SOURCE" "$ZIZI_HOME"
fi
cd "$ZIZI_HOME"

step python
UV="$ZIZI_TOOLS/uv/uv"
if [[ ! -x "$UV" ]]; then
  curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$ZIZI_TOOLS/uv" UV_NO_MODIFY_PATH=1 sh >/dev/null
fi
[[ -x .venv/bin/python ]] || "$UV" venv --quiet --python 3.14 .venv
"$UV" pip install --quiet --python .venv/bin/python -r requirements.txt
PY="$ZIZI_HOME/.venv/bin/python"

# ---------- 3. Hermes ----------
step hermes
if [[ "${ZIZI_SKIP_HERMES:-0}" != 1 ]]; then
  if [[ ! -x "$HOME/.local/bin/hermes" ]]; then
    curl -fsSL https://hermes-agent.nousresearch.com/install.sh \
      | bash -s -- --non-interactive --skip-browser --no-gateway-service
  fi
  ls -d "$HERMES_HOME"/tools/ffmpeg-* >/dev/null 2>&1 || "$HOME/.local/bin/hermes" pm install ffmpeg
fi
"$PY" deploy/configure_hermes.py
# shellcheck disable=SC2086
"$PY" -m zizi_wiki.update --choose $wiki --packs $packs >/dev/null
# Zizi's own crisis handbook (searched in Slovak, shown in each member's language).
"$PY" -m zizi_docs --manifest content/krizova-prirucka/manifest.json >/dev/null

# ---------- 4. Ollama ----------
step ollama
OLLAMA_DIR="$ZIZI_TOOLS/ollama/v$OLLAMA_VERSION"
if [[ ! -x "$OLLAMA_DIR/ollama" ]]; then
  tmp="$(mktemp -d)"
  base="https://github.com/ollama/ollama/releases/download/v$OLLAMA_VERSION"
  curl -fsSL -o "$tmp/ollama-darwin.tgz" "$base/ollama-darwin.tgz"
  curl -fsSL -o "$tmp/sha256sum.txt" "$base/sha256sum.txt"
  want="$(awk '/ollama-darwin.tgz$/ {print $1}' "$tmp/sha256sum.txt")"
  have="$(shasum -a 256 "$tmp/ollama-darwin.tgz" | awk '{print $1}')"
  [[ -n "$want" && "$want" == "$have" ]] || fail "Ollama: checksum mismatch"
  mkdir -p "$OLLAMA_DIR"
  tar -xzf "$tmp/ollama-darwin.tgz" -C "$OLLAMA_DIR"
  rm -rf "$tmp"
fi
ln -sfn "$OLLAMA_DIR" "$ZIZI_TOOLS/ollama/current"
OLLAMA="$ZIZI_TOOLS/ollama/current/ollama"

# ---------- 5. services ----------
if [[ "${ZIZI_SKIP_SERVICES:-0}" != 1 ]]; then
  step services
  out="$(mktemp -d)"
  "$PY" deploy/render.py "$out" --code "$ZIZI_HOME" --data "$ZIZI_HOME/data" --tools "$ZIZI_TOOLS" \
    --hermes-home "$HERMES_HOME" >/dev/null
  sudo -v
  for plist in "$out"/*.plist; do
    label="$(basename "$plist" .plist)"
    sudo launchctl bootout "system/$label" 2>/dev/null || true
    sudo install -m 644 -o root -g wheel "$plist" "/Library/LaunchDaemons/$label.plist"
    sudo launchctl bootstrap system "/Library/LaunchDaemons/$label.plist"
  done
  rm -rf "$out"
fi

# ---------- 6. models ----------
if [[ "${ZIZI_SKIP_MODELS:-0}" != 1 ]]; then
  step models
  for _ in $(seq 30); do "$OLLAMA" list >/dev/null 2>&1 && break; sleep 2; done
  for model in $MODELS; do "$OLLAMA" pull "$model"; done
  "$OLLAMA" create zizi-qwen4-35b-a3b -f ollama/zizi-qwen4-35b-a3b.Modelfile >/dev/null
  "$OLLAMA" create zizi-qwen3.5-4b -f ollama/zizi-qwen3.5-4b.Modelfile >/dev/null
fi

# ---------- voice ----------
if [[ "${ZIZI_SKIP_VOICE:-0}" != 1 && -n "$voice" ]]; then
  step voicestep
  stock=0
  for lang in $voice; do
    [[ "$lang" =~ ^(sk|cs|en|de|pl|hu|ro|es|nl|pt|it|uk|sl)$ ]] || continue
    "$PY" -c "import sys; from zizi_app.voice import ensure_voice; ensure_voice(sys.argv[1])" "$lang"
    if [[ "$lang" == sk ]]; then "$PY" deploy/convert_whisper.py; else stock=1; fi
  done
  if (( stock )); then
    "$PY" -c "from huggingface_hub import snapshot_download as s; s('mlx-community/whisper-large-v3-mlx')" >/dev/null
  fi
  # The speaker check's model (about 26 MB, checksum verified) beside Whisper in $ZIZI_TOOLS;
  # without it the check stays off and Settings says why, so a failed download is no reason to stop.
  "$PY" -c "from zizi_app.speaker_model import download; download()" || true
fi

# ---------- Wikipedia, in the background ----------
if [[ -n "$wiki$packs" && "${ZIZI_SKIP_SERVICES:-0}" != 1 ]]; then
  sudo launchctl kickstart system/sk.zizi.wiki-update 2>/dev/null || true
  printf '\n%s\n' "$(t wikistep)"
fi

# ---------- 8. the family sets Zizi up in the browser ----------
if url="$("$PY" -m zizi_core.setup 2>/dev/null)"; then
  printf '\n\033[1;32m✓ %s\033[0m\n  %s\n\n' "$(t done)" "$url"
else
  url="http://localhost:8770/"
  printf '\n\033[1;32m✓ %s\033[0m\n  %s\n\n' "$(t setupdone)" "$url"
fi
[[ "${ZIZI_NO_OPEN:-0}" == 1 ]] || open "$url"
