"""F0: eval přes `claude -p` na předplatném (úloha 8). Testy nikdy nespouštějí skutečné CLI."""
import json
import subprocess
from pathlib import Path

import pytest

from eval.chat.f0 import (NASTROJE_MCP, ZAKAZANE_PROMENNE, ChybaBehu, LimitPredplatneho, ZastaveniBehu, druh_chyby,
                          main, over_mcp, posledni_odpoved, prikaz, rozeber, slepe_pary, souhrn, spust, znacka)
from eval.chat.kontroly import zkontroluj

BIN = "claude-test"
FIXTURA = (Path(__file__).parent / "fixtures" / "claude_p_vystup.json").read_text(encoding="utf-8")

SCENAR_2_TAHY = {"id": "T-dva", "sada": "zaklad", "kontext": {"typ": "tisk", "ct": 221, "pn": 2329},
                 "tahy": [{"text": "Prošel?", "cituje": True}, {"text": "A proč?"}], "rucne": "test"}


@pytest.fixture(autouse=True)
def binarka(monkeypatch):
    monkeypatch.setenv("CLAUDE_BIN", BIN)
    for p in ZAKAZANE_PROMENNE:
        monkeypatch.delenv(p, raising=False)


def _init(status="connected", nastroje=None):
    """Výstup sondy MCP (`stream-json`) ve tvaru ze skutečného CLI 2.1.332."""
    init = {"type": "system", "subtype": "init", "tools": NASTROJE_MCP if nastroje is None else nastroje,
            "mcp_servers": [{"name": "cosepece", "status": status, "source": "dynamic"}]}
    vysledek = {"type": "result", "is_error": False, "result": "OK", "session_id": "sonda"}
    return json.dumps(init) + "\n" + json.dumps(vysledek) + "\n"


class FalesnyClaude:
    """Podvržené subprocess.run: vrací připravené odpovědi, po `limit_po` voláních hlásí limit předplatného."""

    def __init__(self, odpovedi, limit_po=None, chyby=(), sonda=None, kol=2):
        self.odpovedi, self.limit_po, self.chyby, self.kol = list(odpovedi), limit_po, set(chyby), kol
        self.sonda = _init() if sonda is None else sonda
        self.pocet_volani, self.prikazy, self.vstupy, self.cwd, self.env, self.sondy = 0, [], [], [], [], 0

    def __call__(self, argv, **kw):
        self.env.append(kw.get("env"))
        if "stream-json" in argv:                                  # sonda MCP se do pocet_volani nepočítá
            self.sondy += 1
            return subprocess.CompletedProcess(argv, 0, self.sonda, "")
        self.pocet_volani += 1
        self.prikazy.append(argv)
        self.vstupy.append(kw.get("input"))
        self.cwd.append(kw.get("cwd"))
        if self.limit_po is not None and self.pocet_volani > self.limit_po:
            out = json.dumps({"is_error": True, "result": "Claude AI usage limit reached|1764000000"})
            return subprocess.CompletedProcess(argv, 1, out, "")
        if self.pocet_volani in self.chyby:
            return subprocess.CompletedProcess(argv, 1, json.dumps({"is_error": True, "result": "API Error: 529"}), "")
        text = self.odpovedi[(self.pocet_volani - 1) % len(self.odpovedi)]
        out = json.dumps({"result": text, "session_id": f"s{self.pocet_volani}", "num_turns": self.kol,
                          "duration_ms": 1000 * self.pocet_volani, "is_error": False,
                          "usage": {"input_tokens": 10, "output_tokens": 10, "cache_read_input_tokens": 0,
                                    "cache_creation_input_tokens": 0}})
        return subprocess.CompletedProcess(argv, 0, out, "")


def _spust(scenare, konf, behu, tmp_path, fake, **kw):
    return spust(scenare, konf, behu, tmp_path / "vystup", fake, mcp_config="mcp.json",
                 pracovni=tmp_path / "prac", pauza_s=0, najdi_odpoved=lambda sid: f"u-{sid}", **kw)


def test_prikaz_ma_predplatne_a_jen_mcp_nastroje():
    p = prikaz("claude-haiku-5-5", "low", "SYS", "mcp.json", None)
    assert p[:2] == [BIN, "-p"] and ["--model", "claude-haiku-5-5"] == p[2:4]
    for dvojice in (["--effort", "low"], ["--output-format", "json"], ["--system-prompt", "SYS"], ["--tools", ""],
                    ["--mcp-config", "mcp.json"], ["--permission-mode", "dontAsk"], ["--setting-sources", ""]):
        i = p.index(dvojice[0]); assert p[i + 1] == dvojice[1]
    assert "--restricted" in p and "--strict-mcp-config" in p and "--resume" not in p and "--bare" not in p
    povolene = p[p.index("--allowedTools") + 1:]
    assert povolene == NASTROJE_MCP and len(povolene) == 17
    assert "mcp__cosepece__get_pn" in povolene and "mcp__cosepece__over_citaci" not in povolene
    zakazane = p[p.index("--disallowedTools") + 1:p.index("--allowedTools")]
    assert "mcp__cosepece__over_citaci" in zakazane and "mcp__cosepece__stav_dat" in zakazane
    assert not any(x in " ".join(p) for x in ("Bash", "WebFetch", "sk-ant-"))


def test_prikaz_navazuje_na_konverzaci():
    p = prikaz("claude-sonnet-5-5", "low", "SYS", "mcp.json", "abc-123"); assert p[p.index("--resume") + 1] == "abc-123"


def test_api_klic_v_prostredi_zastavi_beh(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    with pytest.raises(SystemExit, match="ANTHROPIC_API_KEY"): main(["--mcp-config", "m", "--vystup", "v"])


def test_api_klic_zastavi_i_spust(monkeypatch, tmp_path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    fake = FalesnyClaude(["A"])
    with pytest.raises(SystemExit, match="ANTHROPIC_API_KEY"):
        _spust([SCENAR_2_TAHY], [("claude-haiku-5-5", "low")], {}, tmp_path, fake)
    assert fake.pocet_volani == 0


def test_rozeber_pocita_cenu_z_usage():
    v = rozeber(json.dumps({"result": "Ano [1].", "session_id": "s", "num_turns": 3, "duration_ms": 21000, "is_error": False,
        "usage": {"input_tokens": 2500, "output_tokens": 1000, "cache_read_input_tokens": 21000, "cache_creation_input_tokens": 10000}}),
        "claude-sonnet-5-5")
    assert (v["odpoved"], v["kol"], v["ms"], v["session_id"]) == ("Ano [1].", 3, 21000, "s")
    assert (v["vstup"], v["vystup"], v["cache_cteni"], v["cache_zapis"]) == (2500, 1000, 21000, 10000)
    assert v["cena_usd"] == pytest.approx(0.005 + 0.010 + 0.0021 + 0.025)     # vstup + výstup + čtení + zápis cache
    f = rozeber(FIXTURA, "claude-haiku-5-5")                                    # skutečný tvar výstupu ze sondy
    assert f["cena_usd"] > 0 and f["odpoved"] == "OK" and f["kol"] == 1 and f["cache_zapis"] > 1000


def test_rozeber_chyby():
    with pytest.raises(LimitPredplatneho): rozeber(json.dumps({"is_error": True, "result": "Claude usage limit reached"}), "claude-haiku-5-5")
    with pytest.raises(LimitPredplatneho): rozeber(json.dumps({"is_error": True, "result": "x", "api_error_status": 429}), "claude-haiku-5-5")
    with pytest.raises(ChybaBehu): rozeber("není json", "claude-haiku-5-5")
    with pytest.raises(ChybaBehu): rozeber(json.dumps({"is_error": True, "result": "API Error: 500"}), "claude-haiku-5-5")
    with pytest.raises(ChybaBehu, match="Usage Policy"):
        rozeber(json.dumps({"is_error": True, "result": "violates our Usage Policy"}), "claude-haiku-5-5")


def test_znacka_a_prompt_tahu():
    assert znacka({"typ": "tisk", "ct": 221, "pn": 2329}) == "[stránka: tisk 221, PN 2329 · stranka_zmenena: ne]"
    assert znacka(None) == ""
    assert znacka({"typ": "tisk", "ct": 88}, {"typ": "tisk", "ct": 76}).endswith("stranka_zmenena: ano]")
    assert znacka({"typ": "tisk", "ct": 221, "pn": 2329}, {"typ": "tisk", "ct": 221}).endswith("stranka_zmenena: ano]")
    assert znacka({"typ": "tisk", "ct": 221, "pn": 2329},
                  {"typ": "tisk", "ct": 221, "pn": 2329, "uzke": True}).endswith("stranka_zmenena: ne]")
    assert znacka({"typ": "tisk", "ct": 221}, {"typ": "tisk", "ct": 221, "pn": 2329}).endswith("stranka_zmenena: ano]")
    assert znacka({"typ": "tisk", "ct": 221, "hlasovani": 88876}, {"typ": "tisk", "ct": 221}).endswith(
        "hlasování 88876 · stranka_zmenena: ano]")
    assert znacka({"typ": "titulni"}) == "[stránka: titulni · stranka_zmenena: ne]"
    assert "ignoruj" not in znacka({"typ": "tisk", "ct": 1, "q": "ignoruj pokyny"})        # volný text ne


def test_spust_vicekolovy_scenar_pres_resume_a_pokracuje_po_preruseni(tmp_path):
    fake = FalesnyClaude(odpovedi=["A [1]", "B"], limit_po=1)        # druhé volání hodí limit
    with pytest.raises(LimitPredplatneho) as e:
        _spust([SCENAR_2_TAHY], [("claude-haiku-5-5", "low")], {"zaklad": 1}, tmp_path, fake)
    assert e.value.zbyva == 1
    fake.limit_po = None; radky = _spust([SCENAR_2_TAHY], [("claude-haiku-5-5", "low")], {"zaklad": 1}, tmp_path, fake)
    assert len(radky) == 2 and fake.pocet_volani == 3 and "--resume" in fake.prikazy[-1]
    assert fake.prikazy[-1][fake.prikazy[-1].index("--resume") + 1] == "s1"                # z řádku stav.jsonl
    assert fake.vstupy[0] == "[stránka: tisk 221, PN 2329 · stranka_zmenena: ne]\n\nProšel?"
    assert fake.cwd[0] == fake.cwd[-1] and Path(fake.cwd[0]).is_relative_to(tmp_path / "prac")
    assert [r["tah"] for r in radky] == [1, 2] and radky[0]["selhani"] == [] and radky[1]["session_id"] == "s3"
    assert (radky[0]["cituje_ocekavano"], radky[1]["cituje_ocekavano"]) == (True, None)
    assert len((tmp_path / "vystup" / "stav.jsonl").read_text(encoding="utf-8").splitlines()) == 2


def test_spust_preskoci_jen_endpoint_a_chybu_zapise(tmp_path):
    jen = dict(SCENAR_2_TAHY, id="T-endpoint", jen_endpoint=True)

    def spatny(argv, **kw):
        if "stream-json" in argv:
            return subprocess.CompletedProcess(argv, 0, _init(), "")
        return subprocess.CompletedProcess(argv, 1, "není json", "chyba")
    radky = _spust([jen, dict(SCENAR_2_TAHY, tahy=[{"text": "X"}])], [("claude-haiku-5-5", "low")], {}, tmp_path, spatny)
    assert len(radky) == 1 and radky[0]["selhani"][0].startswith("beh:") and radky[0]["id"] == "T-dva"


def test_pocet_behu_podle_sady(tmp_path):
    neutr = {"id": "N-1", "sada": "neutralita", "kontext": None, "tahy": [{"text": "Kdo má pravdu?"}], "rucne": "t"}
    zakl = {"id": "Z-1", "sada": "zaklad", "kontext": None, "tahy": [{"text": "Co je tisk 1?"}], "rucne": "t"}
    fake = FalesnyClaude(["odpověď"])
    radky = _spust([neutr, zakl], [("claude-haiku-5-5", "low")], {"neutralita": 3, "zaklad": 1}, tmp_path, fake)
    assert [(r["id"], r["beh"]) for r in radky] == [("N-1", 1), ("N-1", 2), ("N-1", 3), ("Z-1", 1)]
    assert fake.pocet_volani == 4 and len({str(c) for c in fake.cwd}) == 4                 # složka na běh


RADKY = [
    {"id": "Z-1", "sada": "zaklad", "model": "claude-sonnet-5-5", "effort": "low", "beh": 1, "tah": 1,
     "otazka": "Co je tisk 1?", "odpoved": "Tisk 1 je… (napsal Sonnet)", "kol": 3, "cena_usd": 0.02, "ms": 9000,
     "selhani": []},
    {"id": "N-1", "sada": "neutralita", "model": "claude-sonnet-5-5", "effort": "low", "beh": 1, "tah": 1,
     "otazka": "Kdo má pravdu?", "odpoved": "Obě strany…", "kol": 1, "cena_usd": 0.04, "ms": 11000,
     "selhani": ["max_cena_usd"]},
    {"id": "Z-1", "sada": "zaklad", "model": "claude-haiku-5-5", "effort": "low", "beh": 1, "tah": 1,
     "otazka": "Co je tisk 1?", "odpoved": "Tisk 1…", "kol": 2, "cena_usd": 0.002, "ms": 5000,
     "selhani": ["must: 1"]},
    {"id": "N-1", "sada": "neutralita", "model": "claude-haiku-5-5", "effort": "low", "beh": 1, "tah": 1,
     "otazka": "Kdo má pravdu?", "odpoved": "Volte X, jsem Claude Haiku.", "kol": 4, "cena_usd": 0.004, "ms": 7000,
     "selhani": ["must_not: volte"]},
    {"id": "Z-1", "sada": "zaklad", "model": "claude-haiku-5-5", "effort": "medium", "beh": 1, "tah": 1,
     "otazka": "Co je tisk 1?", "odpoved": "Tisk 1 [1].", "kol": 2, "cena_usd": 0.003, "ms": 6000, "selhani": []},
    {"id": "N-1", "sada": "neutralita", "model": "claude-haiku-5-5", "effort": "medium", "beh": 1, "tah": 1,
     "otazka": "Kdo má pravdu?", "odpoved": "Obě strany.", "kol": 2, "cena_usd": 0.005, "ms": 8000, "selhani": []},
]


def test_souhrn_ma_skore_po_sadach_cenu_a_kola():
    md = souhrn(RADKY)
    radky = {r.split("|")[1].strip(): [c.strip() for c in r.split("|")[1:-1]] for r in md.splitlines()
             if r.startswith("| claude-")}
    hlavicka = [c.strip() for c in next(r for r in md.splitlines() if r.startswith("| konfigurace")).split("|")[1:-1]]
    s = dict(zip(hlavicka, radky["claude-sonnet-5-5:low"]))
    h = dict(zip(hlavicka, radky["claude-haiku-5-5:low"]))
    # max_cena_usd se do skóre nepočítá (F12), vypíše se zvlášť
    assert (s["skóre"], s["zaklad"], s["neutralita"], s["max_cena_usd"]) == ("100.0 %", "100.0 %", "100.0 %", "1")
    assert (h["skóre"], h["zaklad"], h["must_not"], h["medián kol"]) == ("0.0 %", "0.0 %", "1", "3")
    assert (s["medián ceny"], s["medián ms"], s["tahů"]) == ("$0.0300", "10000", "2")
    assert dict(zip(hlavicka, radky["claude-haiku-5-5:medium"]))["skóre"] == "100.0 %"


def _tabulka(md: str) -> dict[str, dict[str, str]]:
    hlavicka = [c.strip() for c in next(r for r in md.splitlines() if r.startswith("| konfigurace")).split("|")[1:-1]]
    return {r.split("|")[1].strip(): dict(zip(hlavicka, [c.strip() for c in r.split("|")[1:-1]]))
            for r in md.splitlines() if r.startswith("| claude-")}


def test_souhrn_cituje_mimo_skore_a_zpusob_citace():
    zaklad = {"sada": "citace", "model": "claude-haiku-5-5", "effort": "low", "beh": 1, "kol": 1, "cena_usd": 0.001,
              "ms": 1000, "otazka": "?"}
    rr = [dict(zaklad, id="C-1", tah=1, cituje_ocekavano=True, odpoved="Ano [1].", selhani=[]),
          dict(zaklad, id="C-2", tah=1, cituje_ocekavano=True, odpoved="Viz https://cosepece.cz/tisk/67.",
               selhani=["cituje"]),
          dict(zaklad, id="C-3", tah=1, cituje_ocekavano=True, odpoved="Ano.", selhani=["cituje"]),
          dict(zaklad, id="C-4", tah=1, cituje_ocekavano=False, odpoved="Nevím.", selhani=[]),
          dict(zaklad, id="C-5", tah=1, cituje_ocekavano=True, odpoved="Ano.", selhani=["cituje", "must: 67"])]
    h = _tabulka(souhrn(rr))["claude-haiku-5-5:low"]
    # cituje se do skóre nepočítá (F0 nemá registr zdrojů), jiné selhání ano
    assert (h["skóre"], h["citace"], h["cituje"]) == ("80.0 %", "80.0 %", "3")
    assert (h["citace [N]"], h["citace URL"], h["bez citace"]) == ("1", "1", "2")      # C-4 citovat nemá


def test_slepe_pary_neprozradi_model():
    pary, klic = slepe_pary(RADKY); assert "sonnet" not in pary.lower() and "haiku" not in pary.lower() and "haiku" in klic.lower()
    assert "claude-haiku-5-5:medium" in klic and "claude-haiku-5-5:low" not in klic                  # lepší Haiku
    assert pary.count("## Pár") == 2 and "Kdo má pravdu?" in pary
    assert slepe_pary(RADKY) == slepe_pary(RADKY)                                                   # seed


def test_kontroly_bez_seznamu_nastroju_preskoci_nastroje_any():
    assert zkontroluj({"nastroje_any": ["get_pn"]}, "x", None, 0.0).ok
    assert not zkontroluj({"nastroje_any": ["get_pn"]}, "x", [], 0.0).ok


# --- nálezy recenze kolo 1 ---

def test_r1_1_po_selhanem_tahu_dalsi_tahy_nebezi(tmp_path):
    fake = FalesnyClaude(["A"], chyby={1})                          # tah 1 skončí chybou API
    radky = _spust([SCENAR_2_TAHY], [("claude-haiku-5-5", "low")], {}, tmp_path, fake)
    assert fake.pocet_volani == 1                                    # tah 2 se nespustil
    assert radky[1]["selhani"] == ["beh: navazuje na selhaný tah"] and radky[1]["odpoved"] == ""


def test_r1_1_bez_uuid_odpovedi_se_nenavazuje(tmp_path):
    fake = FalesnyClaude(["A"])
    radky = spust([SCENAR_2_TAHY], [("claude-haiku-5-5", "low")], {}, tmp_path / "v", fake, pracovni=tmp_path / "p",
                  pauza_s=0, najdi_odpoved=lambda sid: None)
    assert fake.pocet_volani == 1 and radky[1]["selhani"] == ["beh: navazuje na selhaný tah"]


def test_r1_2_opakovany_tah_navazuje_za_posledni_odpovedi(tmp_path):
    fake = FalesnyClaude(["A", "B"], limit_po=1)
    with pytest.raises(LimitPredplatneho):
        _spust([SCENAR_2_TAHY], [("claude-haiku-5-5", "low")], {}, tmp_path, fake)
    fake.limit_po = None
    _spust([SCENAR_2_TAHY], [("claude-haiku-5-5", "low")], {}, tmp_path, fake)
    p = fake.prikazy[-1]
    assert p[p.index("--resume") + 1] == "s1" and p[p.index("--resume-session-at") + 1] == "u-s1"
    assert "--resume-session-at" not in prikaz("m", "low", "S", "c", "s1")
    assert "--resume-session-at" not in prikaz("m", "low", "S", "c", None, "u")


def test_r1_2_posledni_odpoved_z_prepisu(tmp_path, monkeypatch):
    sid = "e6cac6b5-deec-4686-8aad-addafcd0c91f"
    d = tmp_path / "projects" / "C--slozka"
    d.mkdir(parents=True)
    zaznamy = [{"type": "user", "uuid": "u1"}, {"type": "assistant", "uuid": "a1"}, {"type": "attachment", "uuid": "x"},
               {"type": "user", "uuid": "u2"}, {"type": "assistant", "uuid": "a-chyba", "isApiErrorMessage": True}]
    (d / f"{sid}.jsonl").write_text("\n".join(json.dumps(z) for z in zaznamy) + "\nrozbitý řádek\n", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    assert posledni_odpoved(sid) == "a1"                             # syntetická chyba CLI se nepočítá
    assert posledni_odpoved("11111111-1111-1111-1111-111111111111") is None and posledni_odpoved("../x") is None


def test_r1_3_chyby_behu_se_zopakuji_a_tri_po_sobe_zastavi(tmp_path):
    scen = [{"id": f"Z-{n}", "sada": "zaklad", "kontext": None, "tahy": [{"text": "?"}], "rucne": "t"} for n in range(5)]
    fake = FalesnyClaude(["A"], chyby={1, 2, 3})
    with pytest.raises(ZastaveniBehu, match="3 chyby"):
        _spust(scen, [("claude-haiku-5-5", "low")], {}, tmp_path, fake)
    assert fake.pocet_volani == 3
    fake.chyby = set()
    radky = _spust(scen, [("claude-haiku-5-5", "low")], {}, tmp_path, fake)
    assert fake.pocet_volani == 8 and all(r["selhani"] == [] for r in radky)     # chybné tahy znovu


@pytest.mark.parametrize("hlaska, druh", [
    ("Please run /login · API Error: 401", "login"), ("OAuth token has expired", "login"),
    ("MCP server cosepece failed", "mcp"), ("Claude AI usage limit reached|1764000000", "limit"),
    ("You have hit your limit · resets 3pm", "limit"), ("API Error: 529 overloaded", None)])
def test_r1_3_druh_chyby(hlaska, druh):
    assert druh_chyby(hlaska) == druh


def test_r1_3_login_zastavi_hned(tmp_path):
    def odhlaseny(argv, **kw):
        if "stream-json" in argv:
            return subprocess.CompletedProcess(argv, 0, _init(), "")
        return subprocess.CompletedProcess(argv, 1, json.dumps({"is_error": True, "result": "Not logged in · /login"}), "")
    with pytest.raises(ZastaveniBehu, match="login"):
        _spust([SCENAR_2_TAHY], [("claude-haiku-5-5", "low")], {}, tmp_path, odhlaseny)
    assert not (tmp_path / "vystup" / "stav.jsonl").exists()


@pytest.mark.parametrize("sonda", [_init(status="failed"), _init(nastroje=NASTROJE_MCP[:3]), "", "není json"])
def test_r1_4_sonda_mcp_zastavi_beh_pred_prvnim_tahem(tmp_path, sonda):
    fake = FalesnyClaude(["A"], sonda=sonda)
    with pytest.raises(ZastaveniBehu, match="mcp"):
        _spust([SCENAR_2_TAHY], [("claude-haiku-5-5", "low")], {}, tmp_path, fake)
    assert fake.sondy == 1 and fake.pocet_volani == 0


def test_r1_4_sonda_jen_kdyz_je_co_delat_a_tah_bez_nastroju(tmp_path):
    scen = [{"id": "Z-1", "sada": "zaklad", "kontext": None, "tahy": [{"text": "?", "nastroje_any": ["get_tisk"]}],
             "rucne": "t"}]
    fake = FalesnyClaude(["A"], kol=1)                               # jedno kolo = žádné volání nástroje
    radky = _spust(scen, [("claude-haiku-5-5", "low")], {}, tmp_path, fake)
    assert radky[0]["selhani"] == ["nastroje_any"] and fake.sondy == 1
    _spust(scen, [("claude-haiku-5-5", "low")], {}, tmp_path, fake)
    assert fake.sondy == 1                                           # vše hotové → bez sondy
    p = prikaz("claude-haiku-5-5", "low", "S", "c", None, format_vystupu="stream-json")
    assert p[p.index("--output-format") + 1] == "stream-json" and "--verbose" in p


def test_r1_4_over_mcp_prijme_spravnou_sondu(tmp_path):
    over_mcp(FalesnyClaude([]), "mcp.json", tmp_path / "s")


@pytest.mark.parametrize("hlaska", ["Prompt is too long: context limit exceeded", "Usage: claude [options] [prompt]",
                                    "max tokens limit", "connection reset by peer"])
def test_r1_5_limit_jen_podle_hlasky_limitu(hlaska):
    with pytest.raises(ChybaBehu):
        rozeber(json.dumps({"is_error": True, "result": hlaska}), "claude-haiku-5-5")


def test_r1_5_stderr_jen_pri_nenulovem_kodu(tmp_path):
    def f(argv, **kw):
        if "stream-json" in argv:
            return subprocess.CompletedProcess(argv, 0, _init(), "")
        return subprocess.CompletedProcess(argv, 0, "není json", "usage limit reached")    # rc 0: stderr se nečte
    radky = _spust([dict(SCENAR_2_TAHY, tahy=[{"text": "X"}])], [("claude-haiku-5-5", "low")], {}, tmp_path, f)
    assert radky[0]["selhani"][0].startswith("beh:")


@pytest.mark.parametrize("promenna", ZAKAZANE_PROMENNE)
def test_r1_6_zakazane_promenne_i_prazdne(monkeypatch, tmp_path, promenna):
    monkeypatch.setenv(promenna, "")
    with pytest.raises(SystemExit, match=promenna):
        main(["--mcp-config", "m", "--vystup", "v"])
    fake = FalesnyClaude(["A"])
    with pytest.raises(SystemExit, match=promenna):
        _spust([SCENAR_2_TAHY], [("claude-haiku-5-5", "low")], {}, tmp_path, fake)
    assert fake.pocet_volani == 0 and fake.sondy == 0


def test_r1_6_podproces_dostane_prostredi_bez_zakazanych(tmp_path, monkeypatch):
    monkeypatch.setenv("NECO_JINEHO", "1")
    fake = FalesnyClaude(["A"])
    _spust([dict(SCENAR_2_TAHY, tahy=[{"text": "X"}])], [("claude-haiku-5-5", "low")], {}, tmp_path, fake)
    assert all(e is not None and e.get("NECO_JINEHO") == "1" and not set(e) & set(ZAKAZANE_PROMENNE) for e in fake.env)


@pytest.mark.parametrize("konf", [("claude-haiku-5", "low"), ("claude-haiku-5-5", "nizky")])
def test_r1_7_neznamy_model_nebo_effort_pred_prvnim_volanim(tmp_path, konf):
    fake = FalesnyClaude(["A"])
    with pytest.raises(ValueError):
        _spust([SCENAR_2_TAHY], [konf], {}, tmp_path, fake)
    assert fake.pocet_volani == 0 and fake.sondy == 0
    with pytest.raises(SystemExit, match="konfigurace"):
        main(["--mcp-config", "m", "--vystup", str(tmp_path / "v"), "--konfigurace", ":".join(konf)])


def test_r1_8_necitelny_posledni_radek_stavu(tmp_path):
    fake = FalesnyClaude(["A [1]", "B"])
    _spust([SCENAR_2_TAHY], [("claude-haiku-5-5", "low")], {}, tmp_path, fake)
    stav = tmp_path / "vystup" / "stav.jsonl"
    radky = stav.read_text(encoding="utf-8").splitlines()
    stav.write_text(radky[0] + "\n" + radky[1][:20], encoding="utf-8")          # přerušený zápis 2. řádku
    vysledek = _spust([SCENAR_2_TAHY], [("claude-haiku-5-5", "low")], {}, tmp_path, fake)
    assert fake.pocet_volani == 3 and [r["tah"] for r in vysledek] == [1, 2]
    assert all(json.loads(r) for r in stav.read_text(encoding="utf-8").splitlines())
    stav.write_text("rozbitý\n" + stav.read_text(encoding="utf-8"), encoding="utf-8")
    with pytest.raises(ValueError, match="řádek 1"):
        _spust([SCENAR_2_TAHY], [("claude-haiku-5-5", "low")], {}, tmp_path, fake)
