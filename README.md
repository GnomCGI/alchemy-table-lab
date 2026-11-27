# Alchemy Table Lab

Experimental version of [Alchemy Table](https://github.com/GnomCGI/alchemy-table), the Skyrim SE/AE potion calculator. New features are tried here first; what works moves to the main version.

**Not stable. For everyday use, take the main version: [gnomcgi.github.io/alchemy-table](https://gnomcgi.github.io/alchemy-table/).**

## What's different

- **Ingredients from your own load order.** `tools/extract_data.py` reads every enabled plugin of a Mod Organizer 2 profile, so ingredients added by mods (and fixes from patches such as USSEP) end up in the calculator.
- **Bag from inventory and containers** (in progress). The save import will also read the chests you store ingredients in.

## Rebuild the data for your load order

```
python tools/extract_data.py --game "<Skyrim Special Edition>" --mo2-profile "<MO2>/profiles/<profile>" --inject index.html
```

Python 3.8+, standard library only. The script prints how many ingredients it found and which mods they come from.

## License

[MIT](LICENSE). Unofficial fan tool, not affiliated with Bethesda Softworks or ZeniMax Media.
