# Zizi – what the help assistant knows

Zizi is a free, offline family assistant for a Mac with Apple silicon. It runs at home: a web app
(PWA) for the family's phones, tablets and computers, a local language model (Ollama), the Hermes
agent with Zizi's plugin, offline Wikipedia and expert collections, school data from EduPage,
the home's thermostats through Home Assistant, a family calendar, contacts, a home guide with
photos and an emergency handbook. Nothing about the family is sent to a cloud. It is made by
Martin Basila, a Slovak dad of four, and given away free (GPL-3, code at
https://github.com/zizifamily/zizi). It is a **beta**.

Languages: Slovak, Czech and English (app, voice, and installer). Each family member can have
their own language (Settings → Family).

## Requirements
- Mac with Apple silicon (M1 or newer); a Mac mini that stays at home is ideal.
- 64 GB of memory recommended (the main model needs it). With less, the installer warns; Zizi
  will be slow or the model will not fit. Smaller Macs are not supported in the beta.
- macOS 15 or newer.
- At least 60 GB free disk (models ≈ 39 GB), plus the chosen Wikipedia: Slovak ≈ 4 GB with
  pictures / 2 GB without / 1 GB intros; Czech ≈ 10 / 4 / 1 GB; English ≈ 120 / 50 / 13 GB.
  Expert collections: health and emergencies ≈ 16 GB, repairs and home ≈ 12 GB (English).
- Internet and the Mac's administrator password during installation. Afterwards Zizi works
  without internet.

## Installing
1. Open Terminal (Spotlight: ⌘ + space, type "Terminal"), paste and press Enter:
   `curl -fsSL https://zizifamily.com/install.sh | bash`
2. It checks the Mac. If developer tools (git) are missing, macOS offers to install them; when
   that finishes, run the same command again.
3. It asks: Wikipedia languages (type codes like `sk en`, or 0 for none), the size for each
   (1 with pictures, 2 without pictures, 3 intros only), the two expert collections (yes/no), and
   the voice languages. It computes the disk space needed and says so if it does not fit.
4. It installs Zizi's code into ~/Zizi, a Python environment, the Hermes agent, ffmpeg, Ollama
   (in ~/opt/ollama), the voice, and the services. The Mac asks once for the administrator
   password (typing shows nothing; that is normal) so Zizi runs all the time, also after a
   restart.
5. It downloads the language models (≈ 39 GB, usually about an hour). Wikipedia downloads
   afterwards in the background; Zizi can be used meanwhile.
6. At the end the browser opens Zizi with a one-time setup code (valid 2 days). If it does not
   open, use the address the Terminal prints (http://localhost:8770/?setup=…).
Interrupted (internet, sleep, closed Terminal)? Run the same command again: it continues and
deletes nothing. Running it again later also updates Zizi.
The installer must not be run with `sudo`; it asks for the password itself.

## First set-up in the browser
- Pick the language, enter your name, date of birth (optional) and country (for public holidays
  and school breaks). You become the first parent.
- Then Settings opens: add family members (name, parent or child, date of birth).
- Settings has: Family (members, nicknames, birthdays, languages, voice chat on/off, contacts),
  Devices, Access from outside, School breaks and holidays, Home (town for the weather),
  Notifications, Voice, Children and the internet, Knowledge (Wikipedia and collections status,
  free disk), System (versions, whether the services run), EduPage, Your own Claude.

## Phones and other devices
- A parent opens Settings → Add device → Create code. On the new device, open Zizi's address and
  enter the code (valid a few minutes, once). A "shared device" (e.g. a tablet in the kitchen)
  sees only shared things.
- On the phone, add Zizi to the home screen (iPhone: Share → Add to Home Screen; Android: menu →
  Add to Home screen / Install app). Notifications: the bell in the side panel.
- Settings → Devices lists devices; a parent can sign one out.

## Access from outside the home
- By default Zizi works at home on the Wi-Fi. Settings → Access from outside turns on access from
  anywhere with no extra app; the connection is encrypted all the way to the Mac, the relay in
  between cannot read it. A family with its own domain can use Tailscale instead.

## Voice
- Dictation and voice chat in Slovak, Czech and English. Voice chat can be switched per member
  (otherwise dictation only). Voice chat needs a secure address (https) in the browser and
  microphone permission. A new language's voice downloads in the background when chosen.

## School (EduPage)
- Settings → EduPage: the parent's EduPage email and password, Save and verify. Zizi then fetches
  timetable, homework, tests, grades and messages for each child, and can notify. Disconnect
  deletes the stored login; downloaded data stays. A paper timetable can be photographed.

## Home Assistant and heating
- Zizi can talk to Home Assistant (which can run on the same Mac) to show and change thermostats
  per room. Setting it up is more technical; ask in the Discord #nastavenie channel or see the
  GitHub repository.

## Children and privacy
- Parents see everything; children see their own things and shared ones, not their siblings'
  private ones. Lessons marked for parents are hidden from children.
- Settings → Children and the internet: from what age a child may search the web and open whole
  pages. Younger children do not use the internet at all.
- Family data stays on the Mac (in ~/Zizi/data). Do not share that folder.

## Teaching Zizi and the home guide
- Parents can teach Zizi anything (where the water main is, how to restart the boiler, who to
  call), with steps and photos; the whole family can then ask. Also "remember …" in the chat.

## Your own changes with Claude
- With a paid Claude subscription a parent can connect their own Claude (Settings → Your own
  Claude): install Claude Code on the Mac, sign in, switch it on, then ask for changes in plain
  language in the Claude app. Zizi runs the tests before a change is applied; changes can be
  applied or set aside (never lost). Own changes can make later Zizi updates need manual
  reconciliation.

## Troubleshooting (common)
- "Zizi needs a Mac with Apple silicon" / "macOS 15 or newer": the Mac is not supported.
- "not enough free disk space": free space or choose a smaller Wikipedia, then run again.
- Developer tools message: let macOS install them, then run the command again.
- The page does not open after installing: open http://localhost:8770 on the Mac itself.
- A phone cannot reach Zizi at home: phone and Mac must be on the same Wi-Fi; use the Mac's
  address shown in Settings, or turn on Access from outside.
- Settings → System shows whether Zizi (Hermes) and the model (Ollama) are running. Restarting
  the Mac restarts everything.
- Slow first answer after a restart: the model is loading into memory (up to a minute).
For anything not covered: Discord https://zizifamily.com/discord (channels #instalacia,
#nastavenie), GitHub Discussions https://github.com/zizifamily/zizi/discussions, or email
hello@zizifamily.com.

## Money
Zizi is free. Support: https://ko-fi.com/zizifamily. A Claude subscription (only for own changes)
is paid to Anthropic directly.
