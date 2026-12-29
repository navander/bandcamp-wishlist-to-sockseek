# Bandcamp wishlist to Sockseek

Exports a public Bandcamp wishlist as a CSV for
[Sockseek](https://github.com/fiso64/sockseek), from the browser (Tampermonkey or
Violentmonkey) or the command line.

## In the browser

When Bandcamp challenges command-line requests, export from the browser session
instead:

1. Install Tampermonkey or Violentmonkey.
2. Create a new userscript and paste in
   [`bandcamp-wishlist-to-sockseek.user.js`](./bandcamp-wishlist-to-sockseek.user.js).
3. Save the script, open or reload a public Bandcamp wishlist, and click **Export
   Sockseek CSV**. If Bandcamp presents a challenge, complete it in the tab first.
4. The browser downloads `sockseek-wishlist-<username>.csv`. The exporter reads
   wishlist pages at a three-second minimum interval and backs off when Bandcamp
   rate-limits requests. Large wishlists can take a while.

The CSV has `Artist`, `Title`, and `Album` columns. A wishlisted song produces one
song row. A wishlisted album produces one album row with `Title` blank and `Album`
populated, so Sockseek can index albums even when Bandcamp shows no tracklist. Pass
it to Sockseek with `--input-type csv --artist-col Artist --title-col Title
--album-col Album`.

## From the command line

If Bandcamp allows direct requests from your network, export one or more public
wishlists with:

```sh
python3 bandcamp_wishlist_to_sockseek.py \
  https://bandcamp.com/fan-one https://bandcamp.com/fan-two \
  --output sockseek.csv
```

Wishlisted songs become song rows; albums become album rows with a blank `Title`.
Duplicate rows are removed, and release pages are not fetched.

## Tests

```sh
python3 -m unittest
```
