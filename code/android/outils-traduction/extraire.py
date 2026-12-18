import re, sys, json, glob

def jetons(s):
    """Rend (position, texte du littéral) pour chaque chaîne Kotlin simple, commentaires ignorés."""
    i, n = 0, len(s)
    while i < n:
        c = s[i]
        if s.startswith("//", i):
            i = s.find("\n", i); i = n if i < 0 else i; continue
        if s.startswith("/*", i):
            j = s.find("*/", i + 2); i = n if j < 0 else j + 2; continue
        if s.startswith('"""', i):
            j = s.find('"""', i + 3); i = n if j < 0 else j + 3; continue
        if c == "'":
            j = i + 1
            while j < n and s[j] != "'":
                j += 2 if s[j] == "\\" else 1
            i = j + 1; continue
        if c == '"':
            j = i + 1; prof = 0
            while j < n:
                if s[j] == "\\": j += 2; continue
                if s.startswith("${", j): prof += 1; j += 2; continue
                if prof and s[j] == "}": prof -= 1; j += 1; continue
                if s[j] == '"' and not prof: break
                j += 1
            yield i, j + 1, s[i + 1:j]
            i = j + 1; continue
        i += 1

ignore = re.compile(r'(Noyau\.(async|appel)\(|opt\w*\(|get\w*Extra\(|putExtra\(|Log\.\w\(|callAttr\(|has\(|getString\(|getSharedPreferences\(|setRequestProperty\(|Regex\(|jclass\(|Suppress\(|Deprecated\(|SuppressLint\(|startsWith\(|endsWith\(|split\(|contains\(|replace\(|getLong\(|getFloat\(|getBoolean\(|putBoolean\(|putLong\(|putFloat\(|putString\(|newPlainText\(|HandlerThread\(|Thread\(|createMulticastLock\(|newWakeLock\(|== |!= )\s*$')
src, sortie = sys.argv[1], sys.argv[2]
res = {}
for f in sorted(glob.glob(src + "/*.kt")):
    s = open(f, encoding="utf-8").read()
    lits = list(jetons(s))
    k = 0
    while k < len(lits):
        a, b, t = lits[k]
        groupe = [t]; fin = b
        while k + 1 < len(lits) and re.fullmatch(r'\s*\+\s*', s[fin:lits[k + 1][0]]):
            k += 1; groupe.append(lits[k][2]); fin = lits[k][1]
        k += 1
        ligne = s[s.rfind("\n", 0, a) + 1:a]
        if ignore.search(ligne):
            continue
        texte = "".join(groupe).replace('\\n', '\n').replace('\\"', '"').replace("\\$", "$")
        n = [0]
        def trou(mm):
            r = "{%d}" % n[0]; n[0] += 1; return r
        t2 = re.sub(r'\$\{(?:[^{}]|\{[^{}]*\})*\}|\$[a-zA-Z_][\w.]*', trou, texte)
        if not re.search(r'[A-Za-zÀ-ÿ]{3,}', re.sub(r'\{\d\}', '', t2)):
            continue
        if re.fullmatch(r'[A-Za-z0-9_.:/-]+', t2) and not re.search(r'[A-ZÀ-Ý][a-zà-ÿ]', t2):
            continue
        if t2.startswith(("android.", "http", "application/", "image/", "video/", "audio/", "text/", "cm.umutum", "NKUL1", "WIFI:")):
            continue
        if re.fullmatch(r'[a-z_]+', t2):
            continue
        res.setdefault(t2, f.split('/')[-1])
json.dump(res, open(sortie, "w"), ensure_ascii=False, indent=0)
print(len(res), sum(len(x) for x in res))
