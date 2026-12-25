# AI Router Starter

[English](README.md) · [Kierunki rozwoju i przykładowe eksperymenty (EN)](ROADMAP.md)

Symulator wyboru programisty i niezależnego recenzenta do artykułu „Zielone testy, złe rozwiązanie”. Działa offline na fikcyjnych danych. Wystarczy Python 3.10 lub nowszy z biblioteką standardową.

## Uruchomienie

```sh
python3 -B -m unittest -v
python3 -B routing.py
```

Program wypisuje kolejne rozważane kandydatury w formacie (identyfikator, punkty, decyzja). W przykładzie kod dostaje GLM (zai). W recenzji Codex jest zablokowany, wybrany zostaje kolejny w rankingu Gemini. GLM jako autor jest wykluczony. Zmień w wywołaniu recenzji blocked na pusty zbiór i sprawdź, co się stanie. Potem zmień 20 na 50 w danych Claude i porównaj wybór autora.

- routing.py pokazuje dwie role, progi, tempo i pomijanie autorów. Budget(left, elapsed) przyjmuje procent pozostałego limitu i procent czasu, który upłynął od początku tygodniowego okna. Brak wpisu oznacza brak pomiaru. Wynik None oznacza brak uprawnionego kandydata. Wywołujący musi wtedy wstrzymać pracę.
- delivery.py sprawdza kompletność, okna i deklarowane czasy dla jednego dnia. Oryginał musi pochodzić z niezależnego źródła. Każde zlecenie ma unikalny identyfikator. Przykład zakłada poprawne typy danych i nie wylicza czasu przejazdu.
- test_demo.py zawiera testy jednostkowe obu mechanizmów.

Dane są fikcyjne. Program działa offline i nie wywołuje modeli. Pomija historię prób, upływ ważności odczytów, wiele okien, dodatkowe role, kolejkę, izolację procesów i wykonywanie kodu agentów. Kolejność w ORDER dotyczy tylko tego przykładu. W pełnym routerze lista recenzentów obejmuje też Groka.

## Licencja

[MIT](LICENSE) © 2026 Tomasz Lewandowski
