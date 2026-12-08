# Rachunki domowe

Aplikacja Home Assistant (Python + SQLite) do śledzenia rachunków za prąd, gaz i wodę, ze statystykami,
listą płatności i wyliczaniem miesięcznej kwoty do odkładania.

## Instalacja

W Home Assistant dodaj repozytorium `https://github.com/RiderXT/Rachunki`, zainstaluj **Rachunki domowe**,
uzupełnij konfigurację (skrzynka IMAP, PGNiG) i uruchom. Wejście jest z menu bocznego.
Komendy diagnostyczne `python -m app...` z dalszej części uruchamia się wewnątrz kontenera aplikacji.

## Strojenie parsera faktur z wodociągów

Wzorce w `app/water_mail.py` są ogólne, bo układ Twojej faktury nie był znany.
Pobierz jedną fakturę i uruchom:

    python -m app.water_mail --dump /pdf/woda/plik.pdf

Zobaczysz tekst wyciągnięty z PDF-a i to, co parser z niego odczytał (kwota, okres,
numer faktury, zużycie). Gdy czegoś brakuje, popraw regexy `RE_*` albo przyślij mi ten tekst
(zanonimizowany), a dopasuję je. Faktury z niepełnymi danymi dostają status `partial` i można
je uzupełnić w zakładce „Lista”.

## Zakładka Woda

Pokazuje zużycie i koszty osobno dla licznika głównego (dom) i podlicznika (ogród), dla ostatnich
12 miesięcy albo wybranego roku, porównanie z tymi samymi miesiącami rok wcześniej oraz zmianę
ceny za m³. Podział bierze się z pozycji faktury: tytuły zawierające „gospodarstw" to dom,
„pozostali odbiorcy" to ogród (`METER_RULES` w `app/water_mail.py`). Faktury bez rozpoznanych
pozycji są liczone w całości jako „bez podziału".

## Zakładka Gaz

Działa tak jak „Woda”, ale dla jednego licznika: zużycie w kWh i koszty dla ostatnich 12 miesięcy albo
wybranego roku, porównanie z tymi samymi miesiącami rok wcześniej, koszt na kWh na kolejnych fakturach
oraz wykres kosztów miesiąc po miesiącu z nałożonymi latami (sezonowość). Dane pochodzą z importu eBOK
(`python -m app.pgnig --sync`) lub z wgranych PDF-ów.

Zakładka „Gaz” pokazuje też **stan konta u dostawcy** (nadpłata lub zaległość z ostatniej faktury i na ile
miesięcy wystarczy), **z czego składa się rachunek** (abonament, paliwo, dystrybucja stała i zmienna),
**ceny jednostkowe w czasie** oraz **prognozę roczną** przy obecnych cenach. Te dane pochodzą z PDF-ów
faktur: `python -m app.pgnig --sync` pobiera brakujące PDF-y i uzupełnia pozycje oraz stan konta także
w już zaimportowanych fakturach, a `--reparse` odczytuje ponownie zapisane PDF-y (po zmianie parsera).

## Prąd: Enea

Enea nie wysyła faktur mailem, a nowy eBOK nie ma już prostego formularza logowania (strona jest ładowana
skryptem, a logowanie może wymagać kodu SMS), więc faktur nie pobiera się automatycznie. Zamiast tego:

1. **Powiadomienie mailowe** o nowej fakturze zakłada w aplikacji rekord (numer i data). Włączasz je przez
   `ENEA_SENDER=powiadomienia@ebok.enea.pl` w konfiguracji aplikacji (korzysta z `IMAP_*`; obsługuje je usługa `water-sync`).
2. Rekord czeka na PDF (informacja w Faktury → Dodaj). Po wgraniu PDF dopasowuje się po numerze,
   uzupełnia kwotę, okres i datę, a duplikatów nie tworzy.
3. Faktury Enei (rozliczeniowe, z energią i dystrybucją) są odczytywane w całości: kwota, okres, zużycie
   w kWh, **wynik rozliczenia** (nadpłata lub do zapłaty, czyli „skarbonka” u Enei) i pozycje kosztów
   (energia czynna, opłata stała sieciowa, mocowa, zmienna, jakościowa, OZE, kogeneracyjna, abonamentowa).
   Zakładka „Prąd” pokazuje to samo co „Gaz”: stan konta, zużycie i koszty, rok do roku, z czego składa się
   rachunek, ceny jednostkowe w czasie i prognozę roczną przy obecnych cenach.

### Pobranie wielu PDF-ów naraz (np. historia)

Zaloguj się do eBOK Enei w przeglądarce (z kodem SMS), wejdź na stronę faktur i rozwiń pełną listę. Otwórz
konsolę przeglądarki (F12, zakładka Console; Chrome wymaga wpisania `allow pasting`), wklej poniższy
skrypt i naciśnij Enter. Działa wyłącznie w Twojej przeglądarce, na Twojej sesji, i tylko zapisuje pliki
na dysk. Potem przeciągnij je do Faktury → Dodaj.

```js
(async () => {
  const links = [...document.querySelectorAll('[data-action="download-document-api"]')];
  console.log('Znaleziono dokumentów:', links.length);
  for (const el of links) {
    const name = (el.textContent || el.dataset.documentId || 'faktura').trim().replace(/[^A-Za-z0-9_-]+/g, '_');
    try {
      const r = await fetch(el.dataset.url, {credentials: 'include'});
      const type = r.headers.get('content-type') || '';
      const blob = await r.blob();
      if (!type.includes('pdf')) { console.warn(name, 'to nie PDF:', r.status, type, (await blob.text()).slice(0, 200)); continue; }
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob); a.download = name + '.pdf';
      document.body.appendChild(a); a.click(); a.remove();
      await new Promise(res => setTimeout(res, 700));
    } catch (e) { console.warn(name, e); }
  }
  console.log('Gotowe');
})();
```

Skrypt jest napisany na podstawie elementów strony faktur (`data-action="download-document-api"`), ale nie
był testowany na prawdziwej stronie. Jeśli coś nie zadziała, komunikat w konsoli powie, co zwrócił serwer.

## Konta u dostawców i licznik prądu

Dotknij konta na ekranie Start, żeby dodać wpłatę albo ustawić wpłatę comiesięczną. Stan = saldo z ostatniej
faktury + wpłaty po jej wystawieniu - późniejsze faktury bez salda.

**Więcej → Licznik prądu**: aplikacja czyta statystyki długoterminowe sensora z Home Assistant i wylicza korektę
względem licznika Enei z okresów faktur oraz ze spisanych odczytów. Z tego liczy zużycie i koszt od ostatniej
faktury i prognozę bieżącego miesiąca.

## Kredyty

**Więcej → Kredyty**. Kredyt ze stałą ratą: rata, data ostatniej raty i opcjonalnie kwota do spłaty. Kredyt
z odsetkami: kapitał, naliczone odsetki, oprocentowanie, następna rata i liczba rat; saldo rośnie codziennie
o kapitał × stopa / 365, a rata spłaca najpierw odsetki. Po zmianie oprocentowania albo nadpłacie użyj „Edytuj”
i przepisz stan z banku.

**Wpłaty i kalkulator**: zapis nadpłat (krótszy okres albo niższa rata) i rat o innej kwocie; stan można podać
z datą wsteczną i dopisać wpłaty od tego dnia. Kalkulator pokazuje skutek nadpłaty jednorazowej i stałej kwoty
co miesiąc. Raty trafiają do Płatności i stałych wydatków.

## Odkładanie na koszty roczne

Na Starcie, w „Konta i odkładanie”, wiersz **Koszty roczne**: ile odłożone i ile powinno być. Wpłaty dodajesz ręcznie
albo jako stałą co miesiąc; koszty oznaczone jako zapłacone odejmują się same.

## Skarbonka, limity i powiadomienia

**Start → Skarbonka**: stała kwota co miesiąc; wypłaty do oddania, zwroty, wydatki na cel (zmniejszają kwotę
docelową) i poprawka stanu faktycznego.

**Start → Limity i powiadomienia**: deklarowane kwoty na prąd, gaz, wodę i paliwo oraz telefon (aplikacja mobilna HA).
Ostrzeżenie dostaniesz, gdy szacunek przekracza deklarację, gdy konto u dostawcy i wpłaty nie pokryją 3 miesięcy
albo gdy ostatnie 3 miesiące zdrożały rok do roku. To samo ostrzeżenie przychodzi najwyżej raz w miesiącu.

## Paliwo

Rachunki same nie pobierają faktur za paliwo. Bieżące dane i średni miesięczny wydatek pochodzą z aplikacji
Tankowania (plik `/share/tankowania/tankowania.json`). Poglądową historię z poprzednich lat można zaimportować
z eksportu CSV Drivvo w **Więcej → Import**.

## Karta „Miesiąc”

Wszystkie koszty miesiąca w jednym miejscu, z zaznaczaniem, co już zapłacono. Pozycje składają się same z: faktur
za prąd, gaz i wodę wystawionych w tym miesiącu (a gdy faktury jeszcze nie ma: **szacunku** ze średniego kosztu,
który zastąpi faktura po pobraniu), subskrypcji, kosztów okresowych przypadających w tym miesiącu (po dacie płatności)
oraz własnych pozycji (np. czynsz, rata). Zaznaczasz „Zapłacone” i zapisujesz; zaznaczenia są zapamiętywane per pozycja
i miesiąc. Na górze są sumy (razem, zapłacone, zostało) i pasek postępu. **Zaległe** to niezapłacone pozycje z poprzednich
miesięcy, liczone od miesiąca rozpoczęcia śledzenia (domyślnie miesiąc pierwszego otwarcia karty, zmienisz w „Od kiedy
liczyć zaległości”), bez szacunków i bez faktur, po których u dostawcy została nadpłata. Subskrypcje i koszty
okresowe pojawiają się od miesiąca ich dodania.

## Koszty roczne i okresowe

Zakładka „Koszty roczne”: OC, przegląd, ubezpieczenia, podatki, opony itp. (co kwartał, pół roku, rok, 2 lub 3 lata).
Dla każdego kosztu podajesz kwotę, częstotliwość i najbliższy termin; kolejne terminy program liczy sam od podanej daty
co cykl, więc po płatności nic nie trzeba zmieniać. **Wspólną kwotę, którą już odłożyłeś** na takie wydatki, wpisujesz
raz w „Ustawieniach planu” (razem z minimalnym zapasem i horyzontem planu: 6 do 36 miesięcy). Na tej podstawie program
sprawdza **każdy termin płatności** w horyzoncie i wylicza **najniższą stałą wpłatę miesięczną**, przy której w dniu
każdej płatności wystarczy środków (odłożone + wpłaty) na pokrycie wszystkich płatności do tego dnia plus zapas.
Pokazuje też harmonogram płatności (ile będzie środków i ile zostanie po każdej), rozkład na poszczególne koszty
(rata miesięczna = kwota ÷ długość cyklu, miesięcznie do terminu, ile powinno być odłożone dziś przy równym
odkładaniu) oraz średnią ratę docelową. Raty wchodzą do sumy „Stałe wydatki” w „Statystykach” i „Subskrypcjach”.

## Subskrypcje

Zakładka „Subskrypcje” to lista stałych opłat (np. Spotify, HBO, abonament telefoniczny): nazwa, kwota, cykl
(miesięcznie, kwartalnie, rocznie), opcjonalna data jednej z płatności i notatka. Płatności roczne i kwartalne
są przeliczane na miesiąc. Subskrypcję można wstrzymać (odznaczenie „Aktywna”) bez usuwania. Zakładka pokazuje
sumy miesięczne i roczne, **stałe wydatki razem** (subskrypcje + media, opcjonalnie paliwo) oraz najbliższe
płatności w ciągu 30 dni (liczone od podanej daty co cykl). W „Statystykach” są dwie dodatkowe metryki:
subskrypcje na miesiąc i stałe wydatki (media + subskrypcje).

## Przeliczanie faktur z zapisanych PDF-ów

Przycisk „Przelicz faktury z zapisanych PDF-ów” (Faktury → Dodaj) ponownie odczytuje wszystkie zapisane
PDF-y: odtwarza pozycje kosztów, stan konta, kwoty i okresy. Użyj go po aktualizacji programu albo gdy faktury
wgrano starszą wersją. Wynik pokazuje dla każdej faktury liczbę pozycji i ostrzeżenia (brak pozycji, suma
pozycji różna od kwoty). Pozycje kosztów są zapisywane tylko wtedy, gdy ich suma zgadza się z kwotą faktury (z tolerancją na zaokrąglenia);
niespójne pozycje, np. z PDF-a o innym układzie tabeli, są odrzucane, żeby nie zaniżały struktury kosztów i cen.
Dla faktur Enei, których tabeli nie da się odczytać, program próbuje podziału zbiorczego (energia i dystrybucja
razem) z sum sekcji „Ogółem wartość - sprzedaż energii” i „... usługa dystrybucji”, ale tylko gdy po doliczeniu VAT
dokładnie zgadzają się z kwotą faktury. Faktury bez pozycji widać w „Kontroli odczytu pozycji z faktur”.
Przeliczenie można ograniczyć do jednego medium i obserwować na pasku postępu, a z terminala (bez limitów
przeglądarki) uruchomić je poleceniem `python -m app.invoices --reparse prad`
(lub `gaz`, `woda`, `paliwo`, bez argumentu: wszystkie). W zakładkach „Gaz” i „Prąd” jest też „Kontrola odczytu pozycji z faktur”, która
wskazuje faktury odczytane niepełnie.

## Faktury PDF

Zakładka „Faktury PDF”: wybierasz medium, rok i fakturę, klikasz „Pobierz PDF”. Faktury, które nie
mają pliku (np. wpisane ręcznie), możesz uzupełnić, dołączając PDF w tej samej zakładce.
Faktury zawierają dane osobowe i numer konta, więc ustaw `APP_PASSWORD` w konfiguracji aplikacji (puste = bez hasła)
albo trzymaj panel wyłącznie w sieci domowej.

## Wgraj PDF

Zakładka „Wgraj PDF”: przeciągasz pobrane z eBOK pliki (Enea, PGNiG, wodociągi), program rozpoznaje
dostawcę, odczytuje dane i zapisuje fakturę razem z plikiem. Wodociągi mają pełny parser (z podziałem
dom/ogród). Gaz i prąd mają odczyt ogólny, dopasowywany do prawdziwych faktur. Duplikaty są pomijane.

## Gaz: PGNiG / myORLEN eBOK

Konektor loguje się do `ebok.myorlen.pl` (nieoficjalne API tego samego serwisu co przeglądarka), pobiera
listę faktur (numer, data, kwota, okres, zużycie w kWh) i PDF-y. Noty (numery zaczynające się od `N`) są
pomijane (`PGNIG_SKIP_PREFIXES`). W konfiguracji aplikacji: `PGNIG_LOGIN` i `PGNIG_PASSWORD`. Kolejność uruchamiania:

    python -m app.pgnig --probe             # logowanie i struktura odpowiedzi
    python -m app.pgnig --sync --dry-run    # co zostałoby zaimportowane
    python -m app.pgnig --sync              # import faktur i PDF-ów

Pobieranie rusza samo po wpisaniu loginu i hasła w konfiguracji aplikacji.

## Po zmianie parsera

    python -m app.water_mail --reparse       # ponownie sparsuj zapisane PDF-y
    python -m app.water_mail --reset --yes   # usuń faktury z maila i pobierz od nowa

## Link z maila prowadzi do strony pośredniej

Konektor sam wchodzi na stronę z linku, szuka „Pobierz dokument" (zwykły link, `__doPostBack`
w ASP.NET albo przycisk submit) i pobiera PDF. Jeśli nie znajdzie, w logu pojawi się komunikat,
a mail zostanie ponowiony przy następnym przebiegu. Sprawdź wtedy, co jest na stronie:

    python -m app.water_mail --inspect "<link z maila>"

Link zawiera token dostępu do Twojej faktury, więc przed wklejeniem wyniku gdziekolwiek
usuń z niego `AccessPath`.

## Jak liczone jest „ile odkładać”

Każda faktura jest rozkładana równo na dni swojego okresu rozliczeniowego. Dla każdego medium
bierzemy do 12 ostatnich miesięcy w pełni pokrytych fakturami (miesiące z dziurą są pomijane)
i dzielimy sumę przez liczbę tych miesięcy. Tabela pokazuje, ile miesięcy weszło do średniej.

## Dalsze kroki

- Konektor PGNiG: mail z kwotą jako wyzwalacz, uzupełnianie okresu i PDF z eBOK.
- Konektor Enea: scraping portalu albo wpisywanie ręczne.
