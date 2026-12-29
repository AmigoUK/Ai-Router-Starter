# AI Router Starter

[English](README.md) · [Kierunki rozwoju i przykładowe eksperymenty (EN)](ROADMAP.md)

Symulator wyboru programisty i niezależnego recenzenta do artykułu „Zielone testy, złe rozwiązanie”. Działa offline na fikcyjnych danych. Wystarczy Python 3.10 lub nowszy z biblioteką standardową.

## Uruchomienie

```sh
python3 -B -m unittest -v
python3 -B routing.py
```

GitHub Actions uruchamia testy na Ubuntu z Pythonem 3.10 i 3.14. Na macOS uruchom pierwsze polecenie lokalnie dla obu wersji Pythona.

Program wypisuje kolejne rozważane kandydatury w formacie (identyfikator, punkty, decyzja). W przykładzie kod dostaje GLM (zai). W recenzji Codex jest zablokowany, wybrany zostaje kolejny w rankingu Gemini. GLM jako autor jest wykluczony. W example.json ustaw review_blocked na [] i sprawdź, co się stanie. Potem zmień 20 na 50 w danych Claude i porównaj wybór autora.

- routing.py obsługuje role code, review i własne role, progi, tempo i pomijanie autorów. Budget(left, elapsed) przyjmuje procent pozostałego limitu i procent czasu, który upłynął od początku tygodniowego okna. W API Pythona brak wpisu oznacza brak pomiaru. Wynik None oznacza brak uprawnionego kandydata. Wywołujący musi wtedy wstrzymać pracę.
- delivery.py sprawdza kompletność, okna i deklarowane czasy dla jednego dnia. Oryginał musi pochodzić z niezależnego źródła. Każde zlecenie ma unikalny identyfikator. Przykład zakłada poprawne typy danych i nie wylicza czasu przejazdu.
- test_demo.py zawiera testy jednostkowe obu mechanizmów, a panel/tests testy panelu.

Dane w przykładach są fikcyjne. Symulator działa offline i nie wywołuje modeli. Pomija historię prób, upływ ważności odczytów, wiele okien, dodatkowe role, kolejkę, izolację procesów i wykonywanie kodu agentów. Kolejność w ORDER dotyczy tylko tego przykładu. W pełnym routerze lista recenzentów obejmuje też Groka.

## Panel: czas projektów i limity

Folder `panel/` to mały panel dla osób pracujących z Claude Code i Codexem na Linuksie lub macOS. Pokazuje czas pracy agentów na każdym projekcie, eksport miesiąca do CSV, pozostałe limity i to, czy wystarczą do odnowienia. Panel jest po angielsku i działa tylko na Twoim komputerze.

```sh
python3 -m panel --demo    # zmyślone dane, żeby się rozejrzeć
python3 -m panel setup     # kilka pytań: tytuł, strefa czasowa, port, nazwy projektów
python3 -m panel           # wypisuje adres panelu
```

- Zapisuje tylko godziny, nazwy folderów, identyfikatory sesji, liczniki i procenty limitów. Nie zapisuje poleceń, odpowiedzi ani treści plików.
- Claude Code domyślnie usuwa logi po 30 dniach. Jeśli panel nie działa stale, dodaj do crona `python3 -m panel record`. Przykład jest w [README po angielsku](README.md#keep-recording).
- Sam panel nie łączy się z siecią. O limity pytają zainstalowane programy `claude` i `codex`, bez uruchamiania modelu. Można to wyłączyć w `~/.config/ai-router-panel/config.json` polami `"claude_limits": false` i `"codex_limits": false`.
- `python3 -m panel budgets --config example.json --out live.json` wpisuje do scenariusza Twoje prawdziwe limity, a `python3 -B routing.py --config live.json` liczy na nich wybór.

## Licencja

[MIT](LICENSE) © 2026 Tomasz Lewandowski

## Własny scenariusz

Skopiuj example.json do team.json. Zmień modele, kolejność w roles i progi minimum. Uruchom `python3 -B routing.py --config team.json`. Przy osobnej recenzji dodaj `--role review` i podaj każdego autora przez `--author`. Kod wyjścia 0 oznacza wybór, 1 oczekiwanie, 2 błędne dane.
