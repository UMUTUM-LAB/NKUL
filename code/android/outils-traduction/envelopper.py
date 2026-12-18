import re, sys, glob
meth = re.compile(r'\.(setTitle|setMessage|setPositiveButton|setNegativeButton|setNeutralButton)\(')
total = 0
for f in glob.glob(sys.argv[1] + "/*.kt"):
    s = open(f, encoding="utf-8").read()
    out, i = [], 0
    for m in meth.finditer(s):
        if m.start() < i:
            continue
        a = m.end()
        # premier argument : jusqu'à la virgule ou parenthèse fermante de profondeur 0
        j, prof, dans = a, 0, None
        while j < len(s):
            c = s[j]
            if dans:
                if c == "\\": j += 2; continue
                if c == '"': dans = None
            elif c == '"': dans = '"'
            elif c in "([{": prof += 1
            elif c in ")]}":
                if prof == 0: break
                prof -= 1
            elif c == "," and prof == 0: break
            j += 1
        arg = s[a:j]
        if arg.strip().startswith(("tr(", "null", "R.string")) or arg.strip() == "":
            continue
        out.append(s[i:a]); out.append("tr(" + arg + ")"); i = j; total += 1
    out.append(s[i:])
    open(f, "w", encoding="utf-8").write("".join(out))
print(total)
