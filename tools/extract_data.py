#!/usr/bin/env python3
"""
Alchemy Table Lab: rebuild ingredient and effect data from your own load order.

Usage:
    python extract_data.py --game "<Skyrim Special Edition>" --mo2-profile "<MO2>/profiles/<name>" [--inject ../index.html]

Reads every enabled plugin of a Mod Organizer 2 profile (plus the base game, DLC and all
installed Creation Club plugins), finds plugins and BSAs in the profile's enabled mod folders,
and extracts INGR and MGEF records with English and Russian names. Later plugins in the load
order override earlier ones (so USSEP fixes are respected). Writes data.json and fidmap.json
next to this script; with --inject it also replaces the DATA and FIDMAP lines in index.html.
Python 3.8+, standard library only.
"""
import argparse, json, os, re, struct, zlib

BASE = ["Skyrim.esm", "Update.esm", "Dawnguard.esm", "HearthFires.esm", "Dragonborn.esm"]
SRC = {"skyrim": "S", "update": "S", "dawnguard": "DG", "hearthfires": "HF", "dragonborn": "DB",
       "ccbgssse001-fish": "FISH", "ccbgssse025-advdsgs": "SS", "ccbgssse037-curios": "CUR"}
LANGS = ["english", "russian"]
SKIP = {"MS03BlackBriarSecretIngredient"}
MERGE = {"ccBGSSSE025_FlameStalk": "ccBGSSSE037_FlameStalk"}


def lz4_block(src, out):
    i, n = 0, len(src)
    while i < n:
        tok = src[i]; i += 1; lit = tok >> 4
        if lit == 15:
            while True:
                b = src[i]; i += 1; lit += b
                if b != 255: break
        out += src[i:i + lit]; i += lit
        if i >= n: break
        off = src[i] | (src[i + 1] << 8); i += 2; ml = tok & 15
        if ml == 15:
            while True:
                b = src[i]; i += 1; ml += b
                if b != 255: break
        ml += 4; st = len(out) - off
        if off >= ml: out += out[st:st + ml]
        else:
            for k in range(ml): out.append(out[st + k])
    return out


def lz4_frame(data):
    flg = data[4]; p = 6
    if flg & 8: p += 8
    if flg & 1: p += 4
    p += 1; out = bytearray()
    while True:
        bs = struct.unpack_from("<I", data, p)[0]; p += 4
        if bs == 0: break
        unc = bs & 0x80000000; bs &= 0x7FFFFFFF; blk = data[p:p + bs]; p += bs
        if unc: out += blk
        else: lz4_block(blk, out)
        if flg & 0x10: p += 4
    return bytes(out)


def bsa_files(path, want):
    with open(path, "rb") as f:
        _, ver, _, aflags, nfold, _, _, tfln, _ = struct.unpack_from("<4sIIIIIIIH", f.read(36))
        counts = []
        for _ in range(nfold):
            if ver == 105: _, c, _, _ = struct.unpack("<QIIQ", f.read(24))
            else: _, c, _ = struct.unpack("<QII", f.read(16))
            counts.append(c)
        recs = []
        for c in counts:
            ln = f.read(1)[0]; folder = f.read(ln).rstrip(b"\0").decode("latin1")
            for _ in range(c):
                _, sz, fo = struct.unpack("<QII", f.read(16)); recs.append((folder, sz, fo))
        names = f.read(tfln).split(b"\0"); res = {}
        for (folder, sz, fo), n in zip(recs, names):
            full = (folder + "\\" + n.decode("latin1")).lower()
            if not want(full): continue
            f.seek(fo); size = sz & 0x3FFFFFFF; comp = bool(aflags & 4) != bool(sz & 0x40000000)
            if aflags & 0x100:
                l = f.read(1)[0]; f.read(l); size -= l + 1
            data = f.read(size)
            if comp: data = lz4_frame(data[4:]) if ver == 105 else zlib.decompress(data[4:])
            res[full] = data
        return res


def parse_strings(b):
    cnt, _ = struct.unpack_from("<II", b); base = 8 + cnt * 8; res = {}
    for i in range(cnt):
        sid, off = struct.unpack_from("<II", b, 8 + i * 8)
        s = b[base + off:b.index(b"\0", base + off)]
        try: res[sid] = s.decode("utf-8")
        except UnicodeDecodeError: res[sid] = s.decode("cp1252", "replace")
    return res


def subrecords(data):
    p, big = 0, None
    while p < len(data):
        t = data[p:p + 4]; sz = struct.unpack_from("<H", data, p + 4)[0]; p += 6
        if t == b"XXXX": big = struct.unpack_from("<I", data, p)[0]; p += sz; continue
        if big is not None: sz, big = big, None
        yield t, data[p:p + sz]; p += sz


def build_index(game_data, profile):
    """file name (lower) -> path, honouring MO2 mod priority; plus loose strings."""
    files, loose = {}, {}
    def add_dir(d):
        for f in os.listdir(d):
            p = os.path.join(d, f)
            if os.path.isfile(p): files[f.lower()] = p
        sd = os.path.join(d, "Strings")
        if os.path.isdir(sd):
            for f in os.listdir(sd): loose[f.lower()] = os.path.join(sd, f)
    add_dir(game_data)
    mods_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(profile))), "mods")
    lines = open(os.path.join(profile, "modlist.txt"), encoding="utf-8").read().splitlines()
    enabled = [l[1:] for l in lines if l.startswith("+")]
    for m in reversed(enabled):  # bottom of modlist.txt = lowest priority
        d = os.path.join(mods_dir, m)
        if os.path.isdir(d): add_dir(d)
    return files, loose


def load_order(game_root, profile, files):
    order = [p for p in BASE if p.lower() in files]
    ccc = os.path.join(game_root, "Skyrim.ccc")
    if os.path.exists(ccc):
        for l in open(ccc, encoding="utf-8", errors="replace").read().split():
            if l.lower() in files and l not in order: order.append(os.path.basename(files[l.lower()]))
    for l in open(os.path.join(profile, "plugins.txt"), encoding="utf-8", errors="replace").read().splitlines():
        if l.startswith("*"):
            n = l[1:].strip()
            if n.lower() in files and n.lower() not in (o.lower() for o in order): order.append(os.path.basename(files[n.lower()]))
    # Creation Club plugins present but not in Skyrim.ccc (e.g. kept in an MO2 mod)
    for f in sorted(files):
        if f.startswith("cc") and f.endswith((".esm", ".esl")) and f not in (o.lower() for o in order):
            order.insert(len(BASE), os.path.basename(files[f]))
    return order


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--game", required=True, help="Skyrim Special Edition folder (with SkyrimSE.exe)")
    ap.add_argument("--mo2-profile", required=True, help="MO2 profile folder (with modlist.txt and plugins.txt)")
    ap.add_argument("--inject", help="index.html to update in place")
    a = ap.parse_args()
    data_dir = os.path.join(a.game, "Data")
    files, loose = build_index(data_dir, a.mo2_profile)
    order = load_order(a.game, a.mo2_profile, files)

    # only plugins that contain INGR (or MGEF used by them) matter
    strings = {}
    def load_strings(plug):
        if plug in strings: return
        strings[plug] = {}
        for l in LANGS:
            fn = f"{plug}_{l}.strings"
            if fn in loose: strings[plug][l] = parse_strings(open(loose[fn], "rb").read())
        missing = [l for l in LANGS if l not in strings[plug]]
        if not missing: return
        bsas = ["skyrim - interface.bsa"] if plug in ("skyrim", "update", "dawnguard", "hearthfires", "dragonborn") else [plug + ".bsa"]
        for b in bsas:
            if b not in files: continue
            got = bsa_files(files[b], lambda n: n.startswith("strings") and any(n.endswith(f"{plug}_{l}.strings") for l in missing))
            for k, v in got.items():
                lang = os.path.basename(k)[:-8].rsplit("_", 1)[1]
                strings[plug][lang] = parse_strings(v)

    ingr, mgef, origin = {}, {}, {}
    for fn in order:
        bb = open(files[fn.lower()], "rb").read()
        if b"INGR" not in bb and b"MGEF" not in bb: continue
        hsz = struct.unpack_from("<I", bb, 4)[0]; localized = bool(struct.unpack_from("<I", bb, 8)[0] & 0x80)
        masters = [v.rstrip(b"\0").decode("latin1") for t, v in subrecords(bb[24:24 + hsz]) if t == b"MAST"] + [fn]
        plug = os.path.splitext(fn)[0].lower()
        if localized: load_strings(plug)

        def name(sv):
            if not localized:  # plain string: Cyrillic counts as Russian, anything else as English
                s = sv.rstrip(b"\0").decode("utf-8", "replace")
                cyr = any("Ѐ" <= ch <= "ӿ" for ch in s)
                return {"english": None if cyr else s, "russian": s if cyr else None}
            sid = struct.unpack_from("<I", sv)[0]
            return {l: strings.get(plug, {}).get(l, {}).get(sid) for l in LANGS}

        def key(fid):
            mi = fid >> 24; return (masters[mi] if mi < len(masters) else fn) + ":" + format(fid & 0xFFFFFF, "06X")

        def walk(p, end):
            while p < end:
                t = bb[p:p + 4]
                if t == b"GRUP":
                    gs = struct.unpack_from("<I", bb, p + 4)[0]
                    if struct.unpack_from("<i", bb, p + 12)[0] == 0 and bb[p + 8:p + 12] not in (b"INGR", b"MGEF"):
                        p += gs; continue
                    walk(p + 24, p + gs); p += gs; continue
                ds, fl, fid = struct.unpack_from("<III", bb, p + 4)
                if t in (b"INGR", b"MGEF"):
                    data = bb[p + 24:p + 24 + ds]
                    if fl & 0x40000: data = zlib.decompress(data[4:])
                    if fl & 0x20:  # deleted record
                        p += 24 + ds; continue
                    k = key(fid); r = {"file": fn}; effs = []; cur = None
                    for st, sv in subrecords(data):
                        if st == b"EDID": r["edid"] = sv.rstrip(b"\0").decode("latin1")
                        elif st == b"FULL": r["name"] = name(sv)
                        elif t == b"INGR" and st == b"DATA": r["value"], r["weight"] = struct.unpack_from("<If", sv)
                        elif t == b"INGR" and st == b"EFID": cur = {"m": key(struct.unpack_from("<I", sv)[0])}; effs.append(cur)
                        elif t == b"INGR" and st == b"EFIT" and cur is not None: cur["mag"], _, cur["dur"] = struct.unpack_from("<fII", sv)
                        elif t == b"MGEF" and st == b"DATA": r["flags"], r["cost"] = struct.unpack_from("<If", sv)
                    tbl = ingr if t == b"INGR" else mgef
                    if t == b"INGR": r["effects"] = effs
                    old = tbl.get(k)
                    if old:  # keep names from earlier plugin if override has none / no translation
                        nm = r.get("name") or {}
                        on = old.get("name") or {}
                        r["name"] = {l: nm.get(l) or on.get(l) for l in LANGS}
                    tbl[k] = r
                p += 24 + ds
        walk(24 + hsz, len(bb))

    used, I, F = {}, [], {}
    seen = {}
    for k, v in ingr.items():
        ed = v.get("edid")
        if ed in SKIP or not v.get("effects") or not (v.get("name") or {}).get("english") and not (v.get("name") or {}).get("russian"): continue
        plugfile, loc = k.split(":")
        plug = os.path.splitext(plugfile)[0].lower()
        en = v["name"].get("english") or v["name"].get("russian") or ed
        ru = v["name"].get("russian") or en
        sig = (en, tuple((e["m"], round(e.get("mag", 0), 2), e.get("dur", 0)) for e in v["effects"]))
        target = MERGE.get(ed) or seen.get(sig)
        if target and target != ed:
            F[ed] = [plugfile, int(loc, 16), target]; continue
        seen.setdefault(sig, ed)
        effs = []
        for e in v["effects"]:
            if e["m"] not in mgef: continue
            used.setdefault(e["m"], len(used))
            effs.append([used[e["m"]], round(e.get("mag", 0), 2), e.get("dur", 0)])
        if plug in SRC: src = SRC[plug]
        elif plug.startswith("cc"): src = "AE"
        else: src = "M:" + os.path.splitext(plugfile)[0]
        if ed in MERGE.values(): src += "+SS"
        I.append([ed, en, ru, src, v.get("value"), round(v.get("weight", 0), 3), effs])
        F[ed] = [plugfile, int(loc, 16)]
    E = [None] * len(used)
    for m, idx in used.items():
        g = mgef.get(m, {}); nm = g.get("name") or {}
        E[idx] = [g.get("edid"), nm.get("english") or nm.get("russian"), nm.get("russian") or nm.get("english"), g.get("flags", 0), round(g.get("cost", 0), 4)]

    # ---- containers: every placed container (REFR of a CONT) with its name and where it stands ----
    cont, place, refs = {}, {}, {}
    for fn in order:
        bb = open(files[fn.lower()], "rb").read()
        if b"CONT" not in bb: continue
        hsz = struct.unpack_from("<I", bb, 4)[0]; localized = bool(struct.unpack_from("<I", bb, 8)[0] & 0x80)
        masters = [v.rstrip(b"\0").decode("latin1") for t, v in subrecords(bb[24:24 + hsz]) if t == b"MAST"] + [fn]
        plug = os.path.splitext(fn)[0].lower()
        if localized: load_strings(plug)

        def cname(sv):
            if not localized:
                s = sv.rstrip(b"\0").decode("utf-8", "replace")
                cyr = any("Ѐ" <= ch <= "ӿ" for ch in s)
                return {"english": None if cyr else s, "russian": s if cyr else None}
            sid = struct.unpack_from("<I", sv)[0]
            return {l: strings.get(plug, {}).get(l, {}).get(sid) for l in LANGS}

        def ckey(fid):
            mi = fid >> 24; return (masters[mi] if mi < len(masters) else fn).lower() + ":" + format(fid & 0xFFFFFF, "06X")

        def merge(tbl, k, v):
            old = tbl.get(k)
            if old and isinstance(old, dict) and isinstance(v, dict):
                v = dict(v); v["name"] = {l: (v.get("name") or {}).get(l) or (old.get("name") or {}).get(l) for l in LANGS}
            tbl[k] = v

        def walk2(p, end, world, cell):
            while p < end:
                t = bb[p:p + 4]
                if t == b"GRUP":
                    gs, label, gt = struct.unpack_from("<I4si", bb, p + 4)
                    if gt == 0 and label not in (b"CONT", b"CELL", b"WRLD"):
                        p += gs; continue
                    lab = struct.unpack_from("<I", label)[0]
                    if gt == 1: walk2(p + 24, p + gs, ckey(lab), None)
                    elif gt in (6, 8, 9): walk2(p + 24, p + gs, world, ckey(lab))
                    else: walk2(p + 24, p + gs, world, cell)
                    p += gs; continue
                ds, fl, fid = struct.unpack_from("<III", bb, p + 4)
                if t in (b"CONT", b"CELL", b"WRLD", b"REFR") and not fl & 0x20:
                    data = bb[p + 24:p + 24 + ds]
                    if fl & 0x40000: data = zlib.decompress(data[4:])
                    k = ckey(fid)
                    if t == b"REFR":
                        for st, sv in subrecords(data):
                            if st == b"NAME":
                                refs[k] = (ckey(struct.unpack_from("<I", sv)[0]), cell, world); break
                    else:
                        r = {}
                        for st, sv in subrecords(data):
                            if st == b"FULL": r["name"] = cname(sv)
                            elif t == b"CONT" and st == b"DATA": r["respawn"] = bool(sv[0] & 2)
                            elif t == b"CELL" and st == b"DATA": r["interior"] = bool(sv[0] & 1)
                        merge(cont if t == b"CONT" else place, k, r)
                p += 24 + ds
        walk2(24 + hsz, len(bb), None, None)

    names, nidx = [], {}
    def nm(d):
        d = d or {}
        en = d.get("english") or d.get("russian") or ""; ru = d.get("russian") or en
        if not en: return -1
        if (en, ru) not in nidx: nidx[(en, ru)] = len(names); names.append([en, ru])
        return nidx[(en, ru)]
    C = {}
    for rk, (bk, cell, world) in refs.items():
        b = cont.get(bk)
        if b is None: continue
        c = place.get(cell) or {}
        where = c if c.get("interior") or not world else place.get(world) or c
        pf, loc = rk.split(":")
        C.setdefault(pf, []).append([int(loc, 16), nm(b.get("name")), nm(where.get("name")), 1 if b.get("respawn") else 0])
    conts = json.dumps({"N": names, "R": C}, ensure_ascii=False, separators=(",", ":"))
    print(f"containers: {sum(len(v) for v in C.values())} placed containers, {len(names)} names")

    data = json.dumps({"E": E, "I": I}, ensure_ascii=False, separators=(",", ":"))
    fidmap = json.dumps(F, separators=(",", ":"))
    here = os.path.dirname(os.path.abspath(__file__))
    open(os.path.join(here, "data.json"), "w", encoding="utf-8").write(data)
    open(os.path.join(here, "fidmap.json"), "w", encoding="utf-8").write(fidmap)
    open(os.path.join(here, "conts.json"), "w", encoding="utf-8").write(conts)
    mods = sorted({i[3][2:] for i in I if i[3].startswith("M:")})
    print(f"{len(order)} plugins in load order, {len(I)} ingredients, {len(E)} effects, {len(F) - len(I)} merged copies")
    print("ingredients from mods:", ", ".join(f"{m} ({sum(1 for i in I if i[3] == 'M:' + m)})" for m in mods) or "none")
    if a.inject:
        html = open(a.inject, encoding="utf-8").read()
        html = re.sub(r"^const DATA=.*;$", lambda _: "const DATA=" + data + ";", html, count=1, flags=re.M)
        html = re.sub(r"^const FIDMAP=.*;$", lambda _: "const FIDMAP=" + fidmap + ";", html, count=1, flags=re.M)
        html = re.sub(r"^const CONTS=.*;$", lambda _: "const CONTS=" + conts + ";", html, count=1, flags=re.M)
        open(a.inject, "w", encoding="utf-8").write(html)
        print("updated", a.inject)


if __name__ == "__main__":
    main()
