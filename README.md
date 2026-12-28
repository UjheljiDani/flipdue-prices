# Flipdue prices

The subscription prices that the Android app Flipdue fills in, and the script that checks them once a month. The app itself lives elsewhere.

- `catalogue/hu/`: the prices in Hungary. Each has the page it comes from and the day it was last checked.
- `published/prices.pricelist`: the same prices, signed. This is the one file that the app downloads. It is the same for everybody, and asking for it says nothing about who asks.
- `catalogue/updater/`: reads each price again from the service's own page.
- `catalogue/signing/`: makes the signed file.

On the 1st of each month a job checks every price. An unchanged one gets a new date. A changed one is never taken over by itself: it is listed in the issue "Prices to check" until a person has looked at it. Then the list is signed and published.

Names of services belong to their owners. Flipdue is not affiliated with any of them. A wrong price? Please open an issue.
