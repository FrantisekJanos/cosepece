# Eval souvisejici_k_bodu 2026-12-09

Příkaz `python -m eval.souvisejici --falesne` nad sadou `eval/souvisejici_body.json`, tisky do čísla 381 včetně
důvodových zpráv, embeddingy text-embedding-3-large (1024 rozměrů). Hodnotí se jen tisky, projevy sadu nemají.

Sada vlada-2026: 41 bodů, z toho 32 bez souvisejícího tisku; označených dvojic „ano“ 12, s „částečně“ 27. Přesnost a úplnost se počítají z dvojic „ano“, sloupec „z označených“ ze všech označených dvojic.

| pravidlo | nalezeno | ano | částečně | mimo | přesnost | úplnost | z označených | bodů bez tisku s nálezem |
|---|---|---|---|---|---|---|---|---|
| zakon (bod jmenuje zákon z názvu tisku) | 16 | 4 | 12 | 0 | 25 % | 33 % | 59 % | 0 z 32 |
| slova (2+ významná slova v celku) | 9 | 4 | 0 | 5 | 44 % | 33 % | 15 % | 2 z 32 |
| vyznam do 0.4 | 12 | 6 | 0 | 6 | 50 % | 50 % | 22 % | 5 z 32 |
| vyznam do 0.46 | 135 | 11 | 12 | 112 | 8 % | 92 % | 85 % | 20 z 32 |
| nástroj jako celek | 26 | 8 | 12 | 6 | 31 % | 67 % | 74 % | 5 z 32 |

Mimo, zakon (bod jmenuje zákon z názvu tisku):

Nenalezené dvojice „ano“, zakon (bod jmenuje zákon z názvu tisku):
- bod 143: tisk 53 Novela z. o ochraně spotřebitele
- bod 143: tisk 69 Vl.n.z. o digitální ekonomice
- bod 193: tisk 270 Novela z. o důchodovém pojištění
- bod 223: tisk 371 N. z. o Komisi pro přezkum úmrtí dětí
- bod 223: tisk 372 Novela z. o sociálně-právní ochraně dětí
- bod 283: tisk 173 Novela z. - trestní zákoník
- bod 283: tisk 174 Novela z. na ochranu zvířat proti týrání
- bod 393: tisk 144 Vl. n. z. o vstupu a pobytu cizinců

Mimo, slova (2+ významná slova v celku):
- bod 133: tisk 67 Novela z. - stavební zákon
- bod 133: tisk 369 Novela z. - energetický zákon
- bod 283: tisk 317 Novela z. - plemenářský zákon
- bod 293: tisk 64 Vl. n. z. o účetnictví - související
- bod 393: tisk 54 Vl.n.z. o správě dat a o řízeném přístupu k datům

Nenalezené dvojice „ano“, slova (2+ významná slova v celku):
- bod 143: tisk 53 Novela z. o ochraně spotřebitele
- bod 143: tisk 69 Vl.n.z. o digitální ekonomice
- bod 193: tisk 270 Novela z. o důchodovém pojištění
- bod 283: tisk 173 Novela z. - trestní zákoník
- bod 333: tisk 67 Novela z. - stavební zákon
- bod 333: tisk 167 Novela z. - stavební zákon
- bod 373: tisk 322 Novela z. o podpoře sportu
- bod 393: tisk 144 Vl. n. z. o vstupu a pobytu cizinců

Mimo, vyznam do 0.4:
- bod 33: tisk 7 N.z.v souvislosti s přij.zákona o Úřadu pro prevenci korupce
- bod 213: tisk 125 Novela z. o sociálních službách
- bod 233: tisk 367 Novela z. o elektronizaci zdravotnictví
- bod 253: tisk 367 Novela z. o elektronizaci zdravotnictví
- bod 333: tisk 228 Vl.n.z. o registrech ve vzdělávání
- bod 403: tisk 228 Vl.n.z. o registrech ve vzdělávání

Nenalezené dvojice „ano“, vyznam do 0.4:
- bod 143: tisk 53 Novela z. o ochraně spotřebitele
- bod 143: tisk 69 Vl.n.z. o digitální ekonomice
- bod 193: tisk 270 Novela z. o důchodovém pojištění
- bod 223: tisk 371 N. z. o Komisi pro přezkum úmrtí dětí
- bod 333: tisk 167 Novela z. - stavební zákon
- bod 393: tisk 144 Vl. n. z. o vstupu a pobytu cizinců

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
- bod 103: tisk 61 Novela z. o soudnictví ve věcech mládeže
- bod 103: tisk 83 Novela z. o silničním provozu
- bod 103: tisk 208 Novela z. o ochraně zdr. před škodlivými účinky návyk. látek
- bod 103: tisk 213 Novela z. o někt.opatř. v souv. s ozbroj.konf. – Ukrajina
- bod 103: tisk 293 Novela z. o podmín.provozu vozidel na pozemních komunikacích
- bod 103: tisk 321 Novela z. o návykových látkách
- bod 103: tisk 355 Novela z. - trestní řád
- bod 103: tisk 363 Novela z. - trestní řád
- bod 113: tisk 6 Návrh zákona o Úřadu pro prevenci korupce a střetu zájmů
- bod 113: tisk 46 Novela z. o mezinárodní justiční spolupráci ve věcech trest.
- bod 113: tisk 64 Vl. n. z. o účetnictví - související
- bod 113: tisk 111 Novela z. - trestní zákoník
- bod 113: tisk 187 N. z., kterým se mění některé zákony na úseku vnitřní správy
- bod 113: tisk 206 Novela z. o zadávání veřejných zakázek
- bod 113: tisk 213 Novela z. o někt.opatř. v souv. s ozbroj.konf. – Ukrajina
- bod 113: tisk 286 Vl.n.z.,kt.se mění z. v oblasti ochrany obchodního tajemství
- bod 113: tisk 300 Novela z. - zákoník práce
- bod 113: tisk 358 Novela z.o Úřadu pro zastupování státu ve věcech majetkových
- bod 123: tisk 55 Vl.n.z.ke snížení nákladů na zavádění sítí el. komunikací
- bod 123: tisk 56 Vl.n.z.ke snížení nákl.na zavádění sítí el. komunikací-souv.
- bod 123: tisk 71 Novela z. o doplňkovém penzijním spoření
- bod 123: tisk 163 Novela z. o cenách
- bod 123: tisk 186 Novela z. - energetický zákon
- bod 123: tisk 187 N. z., kterým se mění některé zákony na úseku vnitřní správy
- bod 123: tisk 189 Vl.n.z. o evidenci tržeb
- bod 123: tisk 231 Novela z. o České televizi a o Českém rozhlasu
- bod 123: tisk 369 Novela z. - energetický zákon
- bod 143: tisk 62 Vl.n.z. o některých povinn. souvisejících s opravou výrobku
- bod 143: tisk 189 Vl.n.z. o evidenci tržeb
- bod 143: tisk 293 Novela z. o podmín.provozu vozidel na pozemních komunikacích
- bod 163: tisk 83 Novela z. o silničním provozu
- bod 173: tisk 322 Novela z. o podpoře sportu
- bod 183: tisk 76 Návrh zákona o státních zaměstnancích
- bod 183: tisk 228 Vl.n.z. o registrech ve vzdělávání
- bod 183: tisk 300 Novela z. - zákoník práce
- bod 183: tisk 354 Novela z. - školský zákon
- bod 203: tisk 88 Novela z. o dávce státní sociální pomoci
- bod 213: tisk 88 Novela z. o dávce státní sociální pomoci
- bod 213: tisk 125 Novela z. o sociálních službách
- bod 213: tisk 228 Vl.n.z. o registrech ve vzdělávání
- bod 213: tisk 364 Novela z. o zaměstnanosti
- bod 213: tisk 367 Novela z. o elektronizaci zdravotnictví
- bod 223: tisk 4 Novela z. o daních z příjmů
- bod 233: tisk 367 Novela z. o elektronizaci zdravotnictví
- bod 243: tisk 367 Novela z. o elektronizaci zdravotnictví
- bod 253: tisk 228 Vl.n.z. o registrech ve vzdělávání
- bod 253: tisk 367 Novela z. o elektronizaci zdravotnictví
- bod 263: tisk 7 N.z.v souvislosti s přij.zákona o Úřadu pro prevenci korupce
- bod 263: tisk 70 Novela z. o pojistném na veřejné zdr. pojištění
- bod 263: tisk 90 Vl.n.z., kt. se mění některé z. v oblasti veřejných rozpočtů
- bod 263: tisk 235 Novela z. o pojistném na veřejné zdr. pojištění
- bod 263: tisk 367 Novela z. o elektronizaci zdravotnictví
- bod 273: tisk 367 Novela z. o elektronizaci zdravotnictví
- bod 333: tisk 24 Novela z. o obcích
- bod 333: tisk 54 Vl.n.z. o správě dat a o řízeném přístupu k datům
- bod 333: tisk 56 Vl.n.z.ke snížení nákl.na zavádění sítí el. komunikací-souv.
- bod 333: tisk 65 Vl.n.z.,kt.se m.někt.z v souv.s úpr.agend Dig.a inf.agentury
- bod 333: tisk 144 Vl. n. z. o vstupu a pobytu cizinců
- bod 333: tisk 154 N. z. o službách vytvářejících důvěru pro elektr. transakce
- bod 333: tisk 187 N. z., kterým se mění některé zákony na úseku vnitřní správy
- bod 333: tisk 228 Vl.n.z. o registrech ve vzdělávání
- bod 333: tisk 250 N. z. o standardizaci
- bod 333: tisk 293 Novela z. o podmín.provozu vozidel na pozemních komunikacích
- bod 333: tisk 300 Novela z. - zákoník práce
- bod 333: tisk 367 Novela z. o elektronizaci zdravotnictví
- bod 333: tisk 380 Novela z. o pozemkových úpravách
- bod 343: tisk 228 Vl.n.z. o registrech ve vzdělávání
- bod 343: tisk 277 Novela z. o obcích
- bod 353: tisk 322 Novela z. o podpoře sportu
- bod 363: tisk 322 Novela z. o podpoře sportu
- bod 373: tisk 64 Vl. n. z. o účetnictví - související
- bod 373: tisk 76 Návrh zákona o státních zaměstnancích
- bod 373: tisk 274 Novela z. o ochraně veřejného zdraví
- bod 403: tisk 24 Novela z. o obcích
- bod 403: tisk 54 Vl.n.z. o správě dat a o řízeném přístupu k datům
- bod 403: tisk 65 Vl.n.z.,kt.se m.někt.z v souv.s úpr.agend Dig.a inf.agentury
- bod 403: tisk 69 Vl.n.z. o digitální ekonomice
- bod 403: tisk 144 Vl. n. z. o vstupu a pobytu cizinců
- bod 403: tisk 228 Vl.n.z. o registrech ve vzdělávání

Nenalezené dvojice „ano“, vyznam do 0.46:
- bod 393: tisk 144 Vl. n. z. o vstupu a pobytu cizinců

Mimo, nástroj jako celek:
- bod 33: tisk 7 N.z.v souvislosti s přij.zákona o Úřadu pro prevenci korupce
- bod 213: tisk 125 Novela z. o sociálních službách
- bod 233: tisk 367 Novela z. o elektronizaci zdravotnictví
- bod 253: tisk 367 Novela z. o elektronizaci zdravotnictví
- bod 333: tisk 228 Vl.n.z. o registrech ve vzdělávání
- bod 403: tisk 228 Vl.n.z. o registrech ve vzdělávání

Nenalezené dvojice „ano“, nástroj jako celek:
- bod 143: tisk 53 Novela z. o ochraně spotřebitele
- bod 143: tisk 69 Vl.n.z. o digitální ekonomice
- bod 193: tisk 270 Novela z. o důchodovém pojištění
- bod 393: tisk 144 Vl. n. z. o vstupu a pobytu cizinců
