# Eval souvisejici_k_bodu 2026-12-14

Příkaz `python -m eval.souvisejici --falesne` nad sadou `eval/souvisejici_body.json`, tisky do čísla 381 včetně
důvodových zpráv, embeddingy text-embedding-3-large (1024 rozměrů). Hodnotí se jen tisky, projevy sadu nemají.

Měření po spojení vět rozdělených do dvou odstavců (`vlada-2026` má 403 bodů místo 410). Sada má tytéž body
s novým pořadím; body 103 a 112 mají celou větu a bod 112 tím nově jmenuje občanský zákoník, proto k němu přibyly
čtyři označené tisky. Předchozí měření se starým číslováním je v `2026-12-09-souvisejici.md`.

Sada vlada-2026: 41 bodů, z toho 32 bez souvisejícího tisku; označených dvojic „ano“ 13, s „částečně“ 31. Přesnost a úplnost se počítají z dvojic „ano“, sloupec „z označených“ ze všech označených dvojic.

| pravidlo | nalezeno | ano | částečně | mimo | přesnost | úplnost | z označených | bodů bez tisku s nálezem |
|---|---|---|---|---|---|---|---|---|
| zakon (bod jmenuje zákon z názvu tisku) | 21 | 5 | 16 | 0 | 24 % | 38 % | 68 % | 0 z 32 |
| slova (2+ významná slova v celku) | 9 | 4 | 0 | 5 | 44 % | 31 % | 13 % | 2 z 32 |
| vyznam do 0.4 | 14 | 6 | 1 | 7 | 43 % | 46 % | 23 % | 5 z 32 |
| vyznam do 0.46 | 144 | 12 | 16 | 116 | 8 % | 92 % | 90 % | 20 z 32 |
| nástroj jako celek | 32 | 9 | 16 | 7 | 28 % | 69 % | 81 % | 5 z 32 |

Mimo, zakon (bod jmenuje zákon z názvu tisku):

Nenalezené dvojice „ano“, zakon (bod jmenuje zákon z názvu tisku):
- bod 141: tisk 53 Novela z. o ochraně spotřebitele
- bod 141: tisk 69 Vl.n.z. o digitální ekonomice
- bod 188: tisk 270 Novela z. o důchodovém pojištění
- bod 218: tisk 371 N. z. o Komisi pro přezkum úmrtí dětí
- bod 218: tisk 372 Novela z. o sociálně-právní ochraně dětí
- bod 278: tisk 173 Novela z. - trestní zákoník
- bod 278: tisk 174 Novela z. na ochranu zvířat proti týrání
- bod 386: tisk 144 Vl. n. z. o vstupu a pobytu cizinců

Mimo, slova (2+ významná slova v celku):
- bod 131: tisk 67 Novela z. - stavební zákon
- bod 131: tisk 369 Novela z. - energetický zákon
- bod 278: tisk 317 Novela z. - plemenářský zákon
- bod 288: tisk 64 Vl. n. z. o účetnictví - související
- bod 386: tisk 54 Vl.n.z. o správě dat a o řízeném přístupu k datům

Nenalezené dvojice „ano“, slova (2+ významná slova v celku):
- bod 112: tisk 295 Novela z. - občanský zákoník
- bod 141: tisk 53 Novela z. o ochraně spotřebitele
- bod 141: tisk 69 Vl.n.z. o digitální ekonomice
- bod 188: tisk 270 Novela z. o důchodovém pojištění
- bod 278: tisk 173 Novela z. - trestní zákoník
- bod 328: tisk 67 Novela z. - stavební zákon
- bod 328: tisk 167 Novela z. - stavební zákon
- bod 366: tisk 322 Novela z. o podpoře sportu
- bod 386: tisk 144 Vl. n. z. o vstupu a pobytu cizinců

Mimo, vyznam do 0.4:
- bod 33: tisk 7 N.z.v souvislosti s přij.zákona o Úřadu pro prevenci korupce
- bod 103: tisk 321 Novela z. o návykových látkách
- bod 208: tisk 125 Novela z. o sociálních službách
- bod 228: tisk 367 Novela z. o elektronizaci zdravotnictví
- bod 248: tisk 367 Novela z. o elektronizaci zdravotnictví
- bod 328: tisk 228 Vl.n.z. o registrech ve vzdělávání
- bod 396: tisk 228 Vl.n.z. o registrech ve vzdělávání

Nenalezené dvojice „ano“, vyznam do 0.4:
- bod 112: tisk 295 Novela z. - občanský zákoník
- bod 141: tisk 53 Novela z. o ochraně spotřebitele
- bod 141: tisk 69 Vl.n.z. o digitální ekonomice
- bod 188: tisk 270 Novela z. o důchodovém pojištění
- bod 218: tisk 371 N. z. o Komisi pro přezkum úmrtí dětí
- bod 328: tisk 167 Novela z. - stavební zákon
- bod 386: tisk 144 Vl. n. z. o vstupu a pobytu cizinců

Mimo, vyznam do 0.46:
- bod 13: tisk 69 Vl.n.z. o digitální ekonomice
- bod 13: tisk 228 Vl.n.z. o registrech ve vzdělávání
- bod 23: tisk 4 Novela z. o daních z příjmů
- bod 23: tisk 6 Návrh zákona o Úřadu pro prevenci korupce a střetu zájmů
- bod 23: tisk 7 N.z.v souvislosti s přij.zákona o Úřadu pro prevenci korupce
- bod 23: tisk 40 Novela z. o daních z příjmů
- bod 23: tisk 63 Vl. n. z. o účetnictví
- bod 23: tisk 64 Vl. n. z. o účetnictví - související
- bod 23: tisk 69 Vl.n.z. o digitální ekonomice
- bod 23: tisk 90 Vl.n.z., kt. se mění některé z. v oblasti veřejných rozpočtů
- bod 23: tisk 98 Novela z. o mezinárodní spolupráci při správě daní
- bod 23: tisk 101 Vl.n.z. o odčerpání majetku nevysvětleného původu
- bod 23: tisk 106 Novela z. o podmínkách podnikání v oblasti cestovního ruchu
- bod 23: tisk 168 Novela z. o dani z přidané hodnoty
- bod 23: tisk 189 Vl.n.z. o evidenci tržeb
- bod 23: tisk 218 Novela z. o dani z přidané hodnoty
- bod 23: tisk 248 Novela z. o daních z příjmů
- bod 23: tisk 260 Novela z. o evidenci skutečných majitelů
- bod 23: tisk 279 Novela z. o účetnictví
- bod 23: tisk 298 Novela z. o rozpočtovém určení daní
- bod 23: tisk 300 Novela z. - zákoník práce
- bod 23: tisk 311 Novela z. o daních z příjmů
- bod 33: tisk 6 Návrh zákona o Úřadu pro prevenci korupce a střetu zájmů
- bod 33: tisk 7 N.z.v souvislosti s přij.zákona o Úřadu pro prevenci korupce
- bod 33: tisk 90 Vl.n.z., kt. se mění některé z. v oblasti veřejných rozpočtů
- bod 33: tisk 221 Novela z. o střetu zájmů
- bod 43: tisk 297 Novela z. o Policii ČR
- bod 43: tisk 368 Novela z. o kritické infrastruktuře
- bod 53: tisk 24 Novela z. o obcích
- bod 53: tisk 277 Novela z. o obcích
- bod 53: tisk 368 Novela z. o kritické infrastruktuře
- bod 103: tisk 6 Návrh zákona o Úřadu pro prevenci korupce a střetu zájmů
- bod 103: tisk 7 N.z.v souvislosti s přij.zákona o Úřadu pro prevenci korupce
- bod 103: tisk 46 Novela z. o mezinárodní justiční spolupráci ve věcech trest.
- bod 103: tisk 61 Novela z. o soudnictví ve věcech mládeže
- bod 103: tisk 67 Novela z. - stavební zákon
- bod 103: tisk 174 Novela z. na ochranu zvířat proti týrání
- bod 103: tisk 208 Novela z. o ochraně zdr. před škodlivými účinky návyk. látek
- bod 103: tisk 213 Novela z. o někt.opatř. v souv. s ozbroj.konf. – Ukrajina
- bod 103: tisk 293 Novela z. o podmín.provozu vozidel na pozemních komunikacích
- bod 103: tisk 297 Novela z. o Policii ČR
- bod 103: tisk 321 Novela z. o návykových látkách
- bod 103: tisk 355 Novela z. - trestní řád
- bod 103: tisk 363 Novela z. - trestní řád
- bod 112: tisk 24 Novela z. o obcích
- bod 112: tisk 46 Novela z. o mezinárodní justiční spolupráci ve věcech trest.
- bod 112: tisk 61 Novela z. o soudnictví ve věcech mládeže
- bod 112: tisk 69 Vl.n.z. o digitální ekonomice
- bod 112: tisk 111 Novela z. - trestní zákoník
- bod 112: tisk 115 Novela z. - trestní zákoník
- bod 112: tisk 187 N. z., kterým se mění některé zákony na úseku vnitřní správy
- bod 112: tisk 216 Novela z. - trestní zákoník
- bod 112: tisk 286 Vl.n.z.,kt.se mění z. v oblasti ochrany obchodního tajemství
- bod 112: tisk 300 Novela z. - zákoník práce
- bod 112: tisk 329 Novela z. - trestní zákoník
- bod 121: tisk 55 Vl.n.z.ke snížení nákladů na zavádění sítí el. komunikací
- bod 121: tisk 56 Vl.n.z.ke snížení nákl.na zavádění sítí el. komunikací-souv.
- bod 121: tisk 71 Novela z. o doplňkovém penzijním spoření
- bod 121: tisk 163 Novela z. o cenách
- bod 121: tisk 186 Novela z. - energetický zákon
- bod 121: tisk 187 N. z., kterým se mění některé zákony na úseku vnitřní správy
- bod 121: tisk 189 Vl.n.z. o evidenci tržeb
- bod 121: tisk 231 Novela z. o České televizi a o Českém rozhlasu
- bod 121: tisk 369 Novela z. - energetický zákon
- bod 141: tisk 62 Vl.n.z. o některých povinn. souvisejících s opravou výrobku
- bod 141: tisk 189 Vl.n.z. o evidenci tržeb
- bod 141: tisk 293 Novela z. o podmín.provozu vozidel na pozemních komunikacích
- bod 161: tisk 83 Novela z. o silničním provozu
- bod 169: tisk 322 Novela z. o podpoře sportu
- bod 178: tisk 76 Návrh zákona o státních zaměstnancích
- bod 178: tisk 228 Vl.n.z. o registrech ve vzdělávání
- bod 178: tisk 300 Novela z. - zákoník práce
- bod 178: tisk 354 Novela z. - školský zákon
- bod 198: tisk 88 Novela z. o dávce státní sociální pomoci
- bod 208: tisk 88 Novela z. o dávce státní sociální pomoci
- bod 208: tisk 125 Novela z. o sociálních službách
- bod 208: tisk 228 Vl.n.z. o registrech ve vzdělávání
- bod 208: tisk 364 Novela z. o zaměstnanosti
- bod 208: tisk 367 Novela z. o elektronizaci zdravotnictví
- bod 218: tisk 4 Novela z. o daních z příjmů
- bod 228: tisk 367 Novela z. o elektronizaci zdravotnictví
- bod 238: tisk 367 Novela z. o elektronizaci zdravotnictví
- bod 248: tisk 228 Vl.n.z. o registrech ve vzdělávání
- bod 248: tisk 367 Novela z. o elektronizaci zdravotnictví
- bod 258: tisk 7 N.z.v souvislosti s přij.zákona o Úřadu pro prevenci korupce
- bod 258: tisk 70 Novela z. o pojistném na veřejné zdr. pojištění
- bod 258: tisk 90 Vl.n.z., kt. se mění některé z. v oblasti veřejných rozpočtů
- bod 258: tisk 235 Novela z. o pojistném na veřejné zdr. pojištění
- bod 258: tisk 367 Novela z. o elektronizaci zdravotnictví
- bod 268: tisk 367 Novela z. o elektronizaci zdravotnictví
- bod 328: tisk 24 Novela z. o obcích
- bod 328: tisk 54 Vl.n.z. o správě dat a o řízeném přístupu k datům
- bod 328: tisk 56 Vl.n.z.ke snížení nákl.na zavádění sítí el. komunikací-souv.
- bod 328: tisk 65 Vl.n.z.,kt.se m.někt.z v souv.s úpr.agend Dig.a inf.agentury
- bod 328: tisk 144 Vl. n. z. o vstupu a pobytu cizinců
- bod 328: tisk 154 N. z. o službách vytvářejících důvěru pro elektr. transakce
- bod 328: tisk 187 N. z., kterým se mění některé zákony na úseku vnitřní správy
- bod 328: tisk 228 Vl.n.z. o registrech ve vzdělávání
- bod 328: tisk 250 N. z. o standardizaci
- bod 328: tisk 293 Novela z. o podmín.provozu vozidel na pozemních komunikacích
- bod 328: tisk 300 Novela z. - zákoník práce
- bod 328: tisk 367 Novela z. o elektronizaci zdravotnictví
- bod 328: tisk 380 Novela z. o pozemkových úpravách
- bod 338: tisk 228 Vl.n.z. o registrech ve vzdělávání
- bod 338: tisk 277 Novela z. o obcích
- bod 347: tisk 322 Novela z. o podpoře sportu
- bod 357: tisk 322 Novela z. o podpoře sportu
- bod 366: tisk 64 Vl. n. z. o účetnictví - související
- bod 366: tisk 76 Návrh zákona o státních zaměstnancích
- bod 366: tisk 274 Novela z. o ochraně veřejného zdraví
- bod 396: tisk 24 Novela z. o obcích
- bod 396: tisk 54 Vl.n.z. o správě dat a o řízeném přístupu k datům
- bod 396: tisk 65 Vl.n.z.,kt.se m.někt.z v souv.s úpr.agend Dig.a inf.agentury
- bod 396: tisk 69 Vl.n.z. o digitální ekonomice
- bod 396: tisk 144 Vl. n. z. o vstupu a pobytu cizinců
- bod 396: tisk 228 Vl.n.z. o registrech ve vzdělávání

Nenalezené dvojice „ano“, vyznam do 0.46:
- bod 386: tisk 144 Vl. n. z. o vstupu a pobytu cizinců

Mimo, nástroj jako celek:
- bod 33: tisk 7 N.z.v souvislosti s přij.zákona o Úřadu pro prevenci korupce
- bod 103: tisk 321 Novela z. o návykových látkách
- bod 208: tisk 125 Novela z. o sociálních službách
- bod 228: tisk 367 Novela z. o elektronizaci zdravotnictví
- bod 248: tisk 367 Novela z. o elektronizaci zdravotnictví
- bod 328: tisk 228 Vl.n.z. o registrech ve vzdělávání
- bod 396: tisk 228 Vl.n.z. o registrech ve vzdělávání

Nenalezené dvojice „ano“, nástroj jako celek:
- bod 141: tisk 53 Novela z. o ochraně spotřebitele
- bod 141: tisk 69 Vl.n.z. o digitální ekonomice
- bod 188: tisk 270 Novela z. o důchodovém pojištění
- bod 386: tisk 144 Vl. n. z. o vstupu a pobytu cizinců
