# Signed price list

The app downloads one public file. This folder makes it and checks it.

    pricelist1 <key id> <Ed25519 signature, base64>\n
    {"type":"price-list","version":...,"expiresAt":...,"catalogues":[...],"hiddenLogos":[...]}

- The signature covers exactly the bytes after the first line. Do not reformat the file.
- `version`: seconds since 1970 when signed. It only rises.
- `expiresAt`: 45 days later by default, never more than 90.
- `catalogues`: one per country, in the format of `../README.md`.
- `hiddenLogos`: service ids whose logo the app must not show, from `../hidden-logos.json`.
  `sign` reads that file (`--hidden` names another).
- Key id: the first 16 hex characters of the SHA-256 of the raw public key.

Needs Python 3 and OpenSSL 3 (`openssl version`). On macOS the built-in openssl is LibreSSL:
install OpenSSL 3 and set `OPENSSL` to it. On Windows use Git Bash.

## The keys

The private keys are in no repository. `price-1` signs: it is the secret `PRICE_KEY` of this
repository, which only the job in `.github/workflows/prices.yml` can use. `price-2` is the spare,
kept offline. The app knows the public halves of both.

## Publish a list

The job does it with `publish.py`: on the 1st of each month, by hand, and when a price in
`catalogue/hu` changes on `main`. So whatever is on `main` counts as looked at by a person. By hand:

    python3 catalogue/signing/pricelist.py sign --key price-1.pem --previous published/prices.pricelist \
        --out published/prices.pricelist --days 90 catalogue/hu/*.json

## What the app must do


1. Build in both public keys. Ship a signed list with the app.
2. Download: call with `lastVersion` of the list in use. Only `ok` replaces it. On any other
   status, or a failed download, keep the last good list. No message is needed; prices older
   than 90 days already read "may have changed".
3. Keep the accepted file's bytes. At start, check them again with `allowExpired: true` and no
   `lastVersion`. If that fails (for example its key was removed by an update), use the shipped
   list. After an app update, use whichever of the two has the higher version.
4. Expiry only stops an old file being accepted anew. A list already accepted stays in use.

The package checks the signature, age and outer shape. The app still checks each service and
plan as it would any input, and opens `https` links only.

## Change keys

The app trusts a list of keys. To retire one: release an app with that key removed and a new
spare added, and sign with the other key. A lost key needs no hurry. For a leaked key follow
`docs/security/pipeline-security.md`.

## Tests

    python3 catalogue/signing/test_pricelist.py

It runs `test_vectors/cases.json`, whose keys are for tests only.
