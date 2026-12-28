# Price list

Our own list of subscription prices, one folder per country (`hu/`). The app fills in a price from it.

    python3 catalogue/check.py --hidden catalogue/hidden-logos.json catalogue/hu/*.json
    python3 -I catalogue/test_check.py

## Rules

- A price comes from the service's own page or help centre for that country. News and comparison
  sites may help find the page, but never count as the source.
- Regular price only, never an introductory offer. A price that cannot be confirmed is left out;
  the service stays with `"plans": []`.
- Money is an integer in ISO 4217 minor units: 2190 Ft is `219000`.
- Cancel steps come only from the service's public help page, in our own words, 2 to 4 in English
  and Hungarian, with `helpUrl` and `stepsCheckedOn`.

## Hidden logos

`hidden-logos.json` is a list of service ids, `[]` if there are none. The app shows the coloured
first letter instead of their logo. Put an id there when its owner asks us to stop using the logo,
then sign and publish: no app update is needed. The signed list carries it as `hiddenLogos`.

## Addresses not opened

Some sites refuse automatic reading. Their services were added from Apple's public app search only,
with no sign-up or account link, no steps and no prices. `unopened-links.json` names them: nobody
has opened their `website` yet. Remove an entry once a person has.

## Format

    {"schemaVersion": 1, "country": "HU", "updatedOn": "2026-12-22", "services": [
      {"serviceId": "spotify", "name": "Spotify", "aliases": ["Spotify Premium"], "category": "music",
       "simpleIcon": "spotify", "website": "https://www.spotify.com/hu/",
       "cancelUrl": null, "signupUrl": null, "helpUrl": null,
       "steps": null, "stepsCheckedOn": null,
       "plans": [{"planId": "spotify-individual", "name": "Individual", "amountMinor": 219000,
         "currency": "HUF", "unit": "month", "interval": 1, "taxIncluded": true,
         "sourceUrl": "https://www.spotify.com/hu/premium/", "checkedOn": "2026-12-22"}]}]}

- `taxIncluded`: `true` if the page says tax is included, `false` if it says tax is added on top,
  `null` if it does not say. The key is always present.
- All links are `https`. `website` is required; the other links may be `null`.
- `category`: video, music, software, cloud, gaming, reading, education, fitness, shopping,
  telecom, finance, other.
- `simpleIcon`: a slug from `simple-icons` 16.41.0, or `null`.
- `unit`: day, week, month or year, with a whole `interval`.
- `serviceId` and `planId` are unique across all files.
