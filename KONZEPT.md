# MovieSheet: Konzept

Was MovieSheet abbildet, warum so, und was bewusst fehlt. Bedienung und
Betrieb stehen in der [`README.md`](README.md).

## 1. Datenmodell

| Tabelle | Inhalt | Warum so |
|---|---|---|
| `person` | Name, `hidden`, `max_rating` | Bewertungen gehören einer Person, nicht einem Abend. Der erste Start fragt nach den Personen, danach pflegt man sie unter Einstellungen (⚙): anlegen, umbenennen, ausblenden, löschen. Ausgeblendete fehlen in Filtern und Auswahl, ihre Einträge bleiben. Löschen nimmt Wünsche und Bewertungen mit und streicht die Person aus ihren Abenden; ein Abend ohne jemanden geht ganz. „Gemeinsam“ heißt: alle Sichtbaren. `max_rating` ist die höchste Altersfreigabe der Region für die Person (leer: alle), siehe Nachtragen und Empfehlungen. |
| `movie` | Art (Film oder Serie), Titel, Jahr, Genres, Laufzeit, Poster, TMDB-ID und -Wertung; bei Serien die bisher gesendeten Staffeln und der Status; die **Altersfreigabe** der Region | TMDB-Felder sind optional: ohne TMDB legt man Titel von Hand an. Die TMDB-ID gilt je Art (Film 123 und Serie 123 sind verschiedene Titel). Staffeln und Status frischt der Server täglich auf, dafür reicht die zuletzt gesendete Folge, nicht die angekündigte Staffel. Die Freigabe kommt mit den TMDB-Daten (bei Filmen bevorzugt die des Kinostarts); in Deutschland zeigt die Seite die FSK in ihren Farben und „FSK ?“, wenn TMDB keine hat. |
| `viewing` + `viewing_person` | Titel, **wer dabei war** (jede Kombination), **Tag** (JJJJ-MM-TT, optional), bei Serien die **fertige Staffel**, Notiz | Ein Titel kann mehrfach gesehen werden, auch in verschiedener Besetzung. Ohne Tag für Titel, die man aus dem Gedächtnis nachträgt; sie zählen für die Empfehlungen voll mit. Bei Serien gibt es nur „Staffel fertig“, keinen Stand innerhalb der Staffel (den merken sich die Streamingdienste). Der Tag ist ein Kalendertag, kein Zeitstempel, damit ein Abend nicht in einer anderen Zeitzone auf den Folgetag rutscht. Die Datenbank prüft das Format. |
| `rating` | Titel, Person, 1 bis 10 | Eine Bewertung je Person und Titel, bei Serien für die ganze Serie. Fünf Sterne in halben Schritten, ein Tippen speichert. Eine Bewertung zählt auch ohne eingetragenen Abend als gesehen. |
| `want` | Titel, Person | „Wer will ihn sehen?“. Jede Person hat damit ihre eigene Merkliste; die gemeinsame Liste mehrerer Personen sind die Titel, die **alle** von ihnen sehen wollen. Ein eingetragener Abend nimmt die Häkchen aller, die dabei waren; bei Serien erst, wenn sie bei der letzten gesendeten Staffel sind. Kommt danach eine neue Staffel, steht die Serie von selbst wieder auf ihrer Merkliste („Staffel 3 ist da“). Setzt sich jemand auf die Liste, der den Titel schon gesehen hat, heißt das „nochmal“ (↻). |
| `skip` | Person, Art, TMDB-ID, Grund, Titel, Jahr, Poster | Antworten beim Nachtragen, die sonst nirgends stehen. „Nicht gesehen“ ist neutral und kommt nach drei Monaten wieder. „Kein Interesse“ bleibt weg und zählt in den Empfehlungen gegen den Titel; auf die Merkliste setzen, schauen oder bewerten hebt es auf. An der TMDB-ID statt am Titel im Regal, damit es auch für Titel gilt, die noch niemand hinzugefügt hat. Titel und Poster nur für die Liste der Antworten. |
| `provider_cache` | Streaming-Angebote je Titel und Land, eine Woche gültig | Spart TMDB-Abrufe. |
| `account` | Issuer und Subject des Identity Providers, Name, Person im Regal | Nur mit Anmeldung, siehe Abschnitt 5. Issuer und Subject zusammen sind laut OpenID Connect das Einzige, was jemanden sicher wiedererkennt; der Name dient nur der Anzeige. Welche Person man ist, wählt man selbst, es gibt keine Rechte. |
| `session` | angemeldetes Gerät: Hash des Tokens, Konto, Art (Browser oder App), zuletzt benutzt | Browser und App haben je Gerät ein eigenes Token, einzeln abmeldbar. In der Datenbank steht nur der Hash. |
| `login_code` | Hash eines Codes für einmal, zehn Minuten gültig | Für den Notzugang von der Kommandozeile und für die Übergabe an die App. |
| `setting` | eigene Dienste (`my_providers`), eigene Shops (`my_stores`), `free_all`, `buy` | Für „läuft bei uns“, siehe Abschnitt 3. |

## 2. Funktionen

- **Was?**: Filme, Serien oder beides; gilt für Listen und Empfehlungen.
- **Wer?**: Oben tippt man beliebige Personen an (jedes Gerät merkt sich seine Auswahl). Keine Auswahl heißt alles, ein Name die eigene Liste, mehrere Namen das Gemeinsame.
- **Gesehen**: Karten je Titel mit Besetzung, letztem Datum, Anzahl, Sternen je Person. Gefiltert auf Abende, an denen alle Ausgewählten dabei waren.
- **Merkliste**: Titel, die alle Ausgewählten sehen wollen; „↻ nochmal“ markiert, wer ihn schon kennt.
- **Suche** (Titel, Genre) über Gesehen und Merkliste zugleich, gruppiert in Gesehen, Merkliste und „Sonst im Regal“, jede Karte mit farbigem Status.
- **Empfehlungen** für die Ausgewählten (ohne Auswahl: alle Sichtbaren), nachvollziehbar statt Blackbox. Punkte gibt es für: alle wollen ihn sehen (oder ein Teil, halb so viel), TMDB-Wertung, Genre-Vorliebe (wie viel besser als ihr eigener Schnitt sie Titel dieses Genres bei gemeinsamen Abenden bewertet haben, bei wenigen Titeln gedämpft), eine neue Staffel einer angefangenen Serie und „läuft bei euren Diensten“. Jeder Punkt erscheint als Grund neben dem Titel. In Frage kommt nur, was mindestens einer der Ausgewählten sehen will (oder eine neue Staffel); Titel, die nur andere sehen wollen oder gesehen haben, bekommen sie nicht vorgeschlagen. Hat einer der Ausgewählten den Titel schon gesehen, kommt er nur, wenn genau der ihn nochmal sehen will, etwa um ihn den Kindern zu zeigen. „Kein Interesse“ von einem der Ausgewählten kostet je einen halben Punkt und steht als rotes Schild am Titel. Hat einer der Ausgewählten eine Altersfreigabe, gilt die strengste der Gruppe, ein Titel ohne Freigabe gilt als darüber; ein Hinweis nennt Grenze, Person und Zahl der ausgeblendeten Titel, „Alle zeigen“ hebt die Grenze für diese Gruppe auf, bis die Seite neu lädt. Merkliste, Gesehen und Suche filtert sie nicht.
- **Hinzufügen**: Titel und Jahr, mit TMDB eine gemeinsame Trefferliste aus Filmen und Serien. Was schon im Regal steht, zeigt der Dialog sofort mit Merkliste und wer ihn gesehen hat; „Auf die Merkliste“ ergänzt dann nur die Wünsche. Auch der Server legt denselben Titel kein zweites Mal an (gleiche TMDB-ID, oder von Hand gleich geschrieben im selben Jahr).
- **Nachtragen**: für genau eine Person die bei TMDB meistbewerteten Filme und Serien nacheinander, eine Karte mit Poster, Inhalt und wer im Regal schon was dazu hat. Sterne heißt gesehen und bewertet, dazu „Gesehen, ohne Sterne“, „Will ich sehen“, „Nicht gesehen“ und „Kein Interesse“; am Rechner auch per Taste (1 bis 5 und je Sprache eigene Buchstaben, die Seite nennt sie). Die letzte Antwort lässt sich zurücknehmen. Ein Titel kommt dabei ins Regal, gesehen ohne Tag und nur mit dieser Person; eine Serie gilt bis zur zuletzt gesendeten Staffel als gesehen (im Verlauf eine Zeile „Staffeln 1–N“). Jede Karte zeigt die Altersfreigabe (bei TMDB je Titel nachgeschlagen, einen Monat gemerkt). Hat die Person eine Altersfreigabe, filtert TMDB Filme und Serien danach, Titel ohne Freigabe fallen weg; wo Serien eine eigene Skala haben (USA), bleiben sie dann ganz weg. Die Freigaben zur Auswahl liefert TMDB je Region; der Server merkt sie sich in den Einstellungen. Das ist eine Hilfe, kein Jugendschutz: jeder kann die Person wechseln, auch mit Anmeldung. „Meine Antworten“ zeigt alle „Nicht gesehen“ und „Kein Interesse“ der Person; dort lassen sie sich ändern oder vergessen. „Kein Interesse“ gibt es auch im Titeldialog unter „Wer will ihn sehen?“.
- **Netflix-Verlauf** (im Nachtragen): die CSV, die Netflix je Profil unter Wiedergabeaktivität herausgibt (eine Zeile je Folge oder Film). Folgen werden zu Serien mit Staffeln zusammengefasst („Name: Staffel 2: Folge“, auch Teil, Season, Limitierte Serie); ein zweiteiliger Titel gilt als Serie, wenn sein Name mehrfach vorkommt, sonst als Film. Jeder Titel wird bei TMDB gesucht, die Liste zeigt Treffer, Staffeln und den letzten Tag; neue sind vorgewählt. Erst die Bestätigung trägt ein: Filme einmal am letzten Tag, Staffeln je am letzten Tag dieser Staffel, nur für diese Person; was sie schon hat, bleibt. Bewertungen kennt die Datei nicht. Der Abgleich läuft parallel und ohne die Datenbank zu sperren, damit die Seite für alle anderen weiterläuft.
- **Rückblick** (Link unten auf jeder Seite): gesamt oder für ein Jahr, nach dem Tag der Abende. Zahlen, am besten bewertete Titel (mit mehr als einer Bewertung, sobald es genug davon gibt), pro Person Abende, Schnitt und Liebling, wer am häufigsten zusammen schaut, wo die Meinungen um mindestens zwei Sterne auseinandergehen, Genres, Jahrzehnt, im Jahr der stärkste Monat. Abende ohne Datum zählen nur in „Gesamt“. Im Dezember steht über Gesehen ein Hinweis auf das laufende Jahr, im Januar auf das vergangene, sobald es zehn datierte Abende hat.
- **Gesehen eintragen**: Personen antippen (vorbelegt mit denen, die den Titel sehen wollen, sonst die Auswahl oben, sonst alle), „Heute“, „Gestern“, ein Datum oder „Weiß nicht“, dann ein Knopf. Bei Serien ist die nächste noch nicht gesehene Staffel vorausgewählt.

## 3. Streaming-Verfügbarkeit

- **TMDB** (themoviedb.org): Filmdaten, Poster und unter `watch/providers`
  die Streaming-Angebote je Land. **Kostenlos für nicht-kommerzielle
  Nutzung**, Pflicht ist die Nennung von TMDB (steht in der Fußzeile, sobald
  TMDB an ist). Jede Installation braucht ein eigenes kostenloses Konto und
  dessen „API Read Access Token“.
- Die Streaming-Daten bei TMDB **stammen von JustWatch** und müssen als
  JustWatch-Daten gekennzeichnet werden (steht neben den Angeboten).
- **JustWatch selbst** hat eine API nur für Vertragspartner. Inoffizielle
  Zugriffe auf deren interne Schnittstelle (Scraper) verstoßen gegen die
  Bedingungen und brechen ohne Vorwarnung: nicht benutzen.
- TMDB sagt je Titel, ob ein Dienst ihn im Abo, gratis, mit Werbung, zum
  Leihen oder zum Kaufen hat, aber **keine Preise**. Unter **Einstellungen (⚙)**
  stehen die Dienste deshalb in Gruppen, je nachdem, was sie bei den eigenen
  Titeln meistens anbieten: Im Abo, Gratis (mit Schalter „alle zählen“),
  Leihen und Kaufen (mit Schalter, ob Shops überhaupt zählen). Die großen Abos
  (Netflix, Prime Video, Disney+, Apple TV, Paramount+, Crunchyroll, YouTube
  Premium und andere) stehen fest unter „Im Abo“. Dienste, die es nur als
  Amazon- oder Apple-TV-Channel gibt, haben eine eigene Gruppe „Amazon
  Channels“; sie kosten extra. Ein Shop, der manches auch gratis mit Werbung
  zeigt (Rakuten TV), steht zusätzlich unter „Gratis“; die Zahl gilt jeweils
  für die Gruppe. Was bei keinem der eigenen Titel vorkommt, liegt unter
  „Weitere Dienste“. Varianten eines Dienstes („Netflix Kids“, „Paramount+
  Amazon Channel“) gelten als derselbe. „Plex“ ist Plex' Gratis-Angebot mit
  Werbung, nicht ein eigener Plex-Server.
- Empfehlungen: läuft ein Titel bei den eigenen Diensten, gibt es einen Bonus
  und das Logo; sonst, wenn Shops zählen, „Leihen“ oder „Kaufen“ mit den
  Shops. Für Preise verlinkt die Titelseite die Suche bei JustWatch, wo die
  Region bekannt ist, sonst die Angebote bei TMDB.
- Die Angebote holt der Server stündlich im Hintergrund für alle Titel (je
  Titel höchstens einmal die Woche, auf einer Merkliste täglich), damit die
  Empfehlungen nicht auf TMDB warten.
- **Benachrichtigungen** (nur mit `MOVIESHEET_NOTIFY_URL`): Läuft ein Titel
  von einer Merkliste neu bei einem eigenen Dienst, oder bekommt eine Serie,
  die jemand angefangen hat, eine neue Staffel, merkt sich der Server das als
  Neuigkeit und schickt sie stündlich als JSON an den Webhook, je Titel und
  Dienst bzw. Staffel genau einmal. Neu heißt: Der Vergleich alter mit neuen
  Angeboten nach den aktuellen Einstellungen, ein neu angehakter Dienst löst
  also nichts aus. Ab vier Titeln auf einmal kommt eine Sammelnachricht. Ist
  der Webhook nicht erreichbar, versucht der Server es zwei Tage lang weiter.
  Die Nachricht nennt die Personen, für die es gilt, und verlinkt den Titel
  (`#title/<id>`), wenn `MOVIESHEET_URL` gesetzt ist.

## 4. Sprachen und Regionen

- **Oberfläche**: Deutsch und Englisch, je eine Datei unter
  `app/static/lang/`. Die Seite nimmt die erste Browsersprache, für die es
  eine Übersetzung gibt, sonst Englisch; unter Einstellungen lässt sie sich je
  Gerät umstellen. Datum, Zahlen und Aufzählungen formatiert der Browser
  (`Intl`). Der Server schickt keine fertigen Sätze: Gründe der Empfehlungen
  kommen als Daten, Fehlermeldungen übersetzt er nach `Accept-Language`
  (`app/i18n.py`).
- **Inhalte** (Titel, Inhaltsangaben, Genres) kommen in der Sprache, die
  `MOVIESHEET_LANGUAGE` für die ganze Installation festlegt, und werden mit dem
  Titel gespeichert. Ein Haushalt teilt sich das Regal, also auch dessen
  Sprache.
- **Region** (`MOVIESHEET_REGION`): Streaming-Angebote, Altersfreigaben samt
  ihrer Stufen und der Preislink.

## 5. Betrieb

- Nur die Python-Standardbibliothek, kein eigenes Image: Compose und
  Kubernetes starten das offizielle Python-Image mit dem Code (Compose als
  Verzeichnis, Kubernetes als ConfigMap). Eine neue Version ist neuer Code,
  kein Build.
- SQLite in einer Datei; Schema-Änderungen spielt der Server beim Start ein.
- **Anmeldung** nur auf Wunsch, über einen eigenen Identity Provider mit
  OpenID Connect (`app/auth.py`, Einrichtung in der README). Ohne
  `MOVIESHEET_OIDC_ISSUER` ist alles offen wie eh und je; eine halbe
  Konfiguration startet nicht, damit niemand ein offenes Regal für geschützt
  hält.
  - **Keine Passwörter in MovieSheet**: Wer hereindarf, entscheidet der
    Provider. Fällt er aus, druckt `python -m app.auth` auf dem Server einen
    Link für eine Anmeldung. Das kann nur, wer ohnehin an die Datenbank kommt.
  - **Keine Rechte**: Ein Abend gehört mehreren, Kinder haben kein Konto. Die
    Person zum Konto wählt nur vor.
  - **Eigene Sitzungen**, 90 Tage ab der letzten Benutzung: Ein Neustart des
    Providers meldet niemanden ab. Dafür beendet eine Sperre dort keine
    Sitzung hier; das geht in den Einstellungen.
  - **Die iPhone-App** öffnet dieselbe Anmeldung im Systembrowser und
    bekommt am Ende einen Code, den nur sie gegen ein Token tauschen kann
    (PKCE zwischen App und Server). So reicht beim Provider ein Client, und
    die App muss von ihm nichts wissen. Weiter in die App geht es erst mit
    einem Tippen, damit kein Link ein Gerät ungefragt anmeldet.
  - **Signatur des ID-Tokens**: wird nicht geprüft, die Standardbibliothek kann
    kein RSA. Das Token kommt direkt vom Token-Endpunkt, dann darf laut OpenID
    Connect Core, 3.1.3.7 Nr. 6, das TLS-Zertifikat an ihre Stelle treten.
    Deshalb muss der Provider HTTPS sprechen, und der Server folgt dort keinen
    Weiterleitungen.

## 6. Bewusst nicht drin

Eigene Passwörter und Rechte, Import aus Letterboxd oder Trakt, Bearbeiten von Titeln,
Stand innerhalb einer Staffel, Erinnerungen, Bilder in voller Auflösung,
Preise der Leih- und Kaufangebote.
