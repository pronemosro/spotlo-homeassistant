# Spotlo pro Home Assistant

Spotové ceny elektřiny ze Spotlo jako senzory v Home Assistantu. Ceny jsou podle tarifu tvého místa a stejné jako v aplikaci: s DPH a distribucí, pokud je v Nastavení nevypneš.

## Instalace

### Přes HACS

1. HACS, menu vpravo nahoře, Custom repositories.
2. Vlož `https://github.com/pronemosro/spotlo-homeassistant`, kategorie Integration, Add.
3. Najdi Spotlo v HACS, stáhni a restartuj Home Assistant (2025.3 nebo novější).
4. Nastavení, Zařízení a služby, Přidat integraci, Spotlo.

### Ručně

1. Zkopíruj složku `custom_components/spotlo` do složky `custom_components` svého Home Assistantu (2025.3 nebo novější) a restartuj ho.
2. Nastavení, Zařízení a služby, Přidat integraci, Spotlo.

Zadej adresu serveru (výchozí `https://spotlo.pronemosro.cz` stačí), API klíč z aplikace (Nastavení, API klíče) a vyber místo.

Jedno místo = jedna položka integrace. Další místo přidáš stejným postupem.

## Entity

| Entita | Co ukazuje |
|---|---|
| Cena teď | Kč/kWh aktuálního intervalu; v atributu `intervals` jsou všechny známé intervaly (`start`, `end`, `price`) |
| Nejnižší / nejvyšší cena dnes | Kč/kWh |
| Pořadí ceny dnes | 1 = nejlevnější interval dneška |
| Začátek a cena nejlevnějšího okna | nejbližší nejlevnější okno (dvě hodiny) podle serveru, dnes nebo zítra |
| Zítřek k dispozici | zapne se, jakmile jsou známé ceny zítřka (kolem 13:30) |
| Předpověď ceny zítra až za 7 dní | průměrný odhad ceny dne v Kč/kWh (bez distribuce a DPH); atributy `day`, `status`, `cheapest_window_start` a `cheapest_window_end` (nejlevnější dvouhodinové okno) a `hours` s hodinovými hodnotami `start`, `p10`, `p50`, `p90` |

Předpověď je odhad, ne oficiální cena. Je to spotová cena bez distribuce a DPH (atribut `price_type: spot`), proto ji nejde přímo porovnat s cenou místa. Atribut `stale` je `true`, když server dlouho nevydal novou předpověď. Dokud den není zveřejněný, má senzor stav `unknown` a atribut `status` je `preparing`. Atribut `hours` se neukládá do historie.

Atribut `intervals` se neukládá do historie.

### Prodej přebytků

Tyto entity vzniknou jen u místa, které má v aplikaci zapnutý prodej (výkupní cena). Když prodej v aplikaci vypneš, přejdou do nedostupných.

| Entita | Co ukazuje |
|---|---|
| Výkupní cena teď | Kč/kWh: spotová cena mínus tvoje srážka, bez DPH a distribuce, stejná jako na obrazovce Prodej; v atributu `intervals` jsou všechny známé intervaly (`start`, `end`, `price`), neukládá se do historie |
| Teď prodávej | zapnuto, když běží jedna ze 3 nejlepších hodin dne podle serveru (stejné jako v aplikaci) a výkupní cena je kladná |
| Začátek dalšího okna prodeje | čas, kdy „Teď prodávej“ příště zapne: kladná výkupní cena uvnitř nejlepších hodin, navazující intervaly jsou jedno okno; bez takového okna „neznámý“ |

Stav „Teď prodávej“ se přepíná z dat v paměti každou čtvrthodinu (5 sekund po začátku), nejdřív a bez čekání na server. Bez ceny pro aktuální čas jsou entity nedostupné a „Teď prodávej“ není zapnuté. Doplněk nic neovládá, jen ukazuje; když Home Assistant neběží, nepřepočítává nic.

#### Příklad automatizace

Názvy entit a rezervu baterie (30 %) uprav podle sebe. Před ostrým použitím si ověř, jak se tvůj střídač chová při zapnutí a vypnutí prodeje.

Dvě automatizace: první prodej zapne, druhá („Pojistka prodeje“) hlídá stav, ne přechod. Vypne prodej, kdykoli přepínač není vypnutý a signál není zapnutý, nebo je baterie na rezervě či nedostupná. Běží při startu Home Assistantu, při změně signálu nebo baterie a každou minutu, takže zachytí i restart uprostřed prodeje, chybu při zapnutí a nedostupná čidla.

```yaml
automation:
  - alias: Prodej přebytků
    mode: restart
    trigger:
      - platform: state
        entity_id: binary_sensor.misto_sell_now
        to: "on"
    condition:
      - condition: template
        value_template: "{{ states('sensor.baterie_stav_nabiti') | float(0) > 30 }}"
    action:
      - service: switch.turn_on
        target:
          entity_id: switch.stridac_prodej
        continue_on_error: true
      - wait_for_trigger:
          - platform: state
            entity_id: binary_sensor.misto_sell_now
            from: "on"
        timeout: "03:05:00"
        continue_on_timeout: true
      - service: switch.turn_off
        target:
          entity_id: switch.stridac_prodej

  - alias: Pojistka prodeje
    mode: single
    trigger:
      - platform: homeassistant
        event: start
      - platform: state
        entity_id:
          - binary_sensor.misto_sell_now
          - sensor.baterie_stav_nabiti
      - platform: time_pattern
        minutes: "/1"
    condition:
      - condition: template
        value_template: >
          {{ not is_state('switch.stridac_prodej', 'off')
             and (not is_state('binary_sensor.misto_sell_now', 'on')
                  or states('sensor.baterie_stav_nabiti') | float(0) <= 30) }}
    action:
      - service: switch.turn_off
        target:
          entity_id: switch.stridac_prodej
```

- Časový limit 3 h 5 min pokryje i tři navazující nejlepší hodiny. Platí jen do restartu Home Assistantu nebo znovunačtení automatizací; potom prodej ukončí pojistka podle signálu.
- Pojistka vypne i prodej, který jsi zapnul ručně, kdykoli signál není zapnutý.
- Když zapnutí selže, prodej se prostě nespustí; další pokus je až při dalším zapnutí signálu.
- Když Home Assistant spadne úplně, nevypne nic. Minimální nabití baterie a časový limit proto nastav i přímo ve střídači.

## Dotazy na server

Limit je 1 000 dotazů denně na klíč, společný pro všechny instalace a místa s tímto klíčem. Doporuč si samostatný klíč pro každou instalaci Home Assistantu.

- Místo s prodejem: dotaz s každým čtvrthodinovým tikem (96 denně na místo), aby se vypnutí prodeje a změna srážky projevily do čtvrthodiny.
- Předpověď: jeden dotaz na server nejvýš jednou za 3 hodiny (5 minut po neúspěchu), společný `Retry-After` s cenami.
- Ostatní místa: jen když chybí zítřek (po 13:30, nejvýš jednou za 15 minut) nebo jsou data stará 6 hodin.
- Dotaz má časový limit 30 sekund. Senzory se přepínají z dat v paměti, ne až po odpovědi.
- Server odpoví 429: integrace počká dobu z `Retry-After`; do té doby platí poslední známá data.
- Výpadek serveru: platí poslední známá data, dokud pokrývají aktuální čas. Po vyčerpání známých cen jsou entity nedostupné, nic se nedopočítává.
- Místo bylo smazáno (404): data se zahodí a entity jsou nedostupné.
- Klíč přestal platit: data se zahodí a Home Assistant nabídne zadání nového klíče.

Klíč se nikde neloguje a diagnostika ho neobsahuje.

## evcc

```yaml
tariffs:
  grid:
    type: custom
    forecast:
      source: http
      uri: https://spotlo.pronemosro.cz/api/v1/integration/evcc?site=dum
      auth:
        type: bearer
        token: <API klíč>
    interval: 1h
```

Evcc si bere ceny přímo ze serveru, ne přes Home Assistant. Jeden dotaz vrací dnešek i zítřek.

## Vývoj

```
pip install pytest-homeassistant-custom-component==0.13.236
pytest
```
