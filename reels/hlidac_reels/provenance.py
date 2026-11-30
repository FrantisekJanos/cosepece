"""Strojově čitelné označení AI ve videu Reels (AI Act čl. 50 odst. 2, audit F6).

Dvě vrstvy, obě po renderu (render.render_reel):
1. XMP v MP4 (box uuid BE7ACFCB-…, jak ho čte exiftool): IPTC `Iptc4xmpExt:DigitalSourceType` =
   compositeWithTrainedAlgorithmicMedia (obraz skládá šablona, texty napsal model) a popis v dc:description.
   Box se připojí na konec souboru, posuny dat v moov se tím nemění. Bez závislostí, běží vždy.
2. C2PA manifest (knihovna c2pa-python, volitelná): akce c2pa.created se stejným digitalSourceType, podepsaná
   certifikátem z REELS_C2PA_CERT (řetěz PEM) a klíčem REELS_C2PA_KEY (PEM, ES256). Bez proměnných nebo bez knihovny
   se krok přeskočí a video má jen XMP. Vlastní (self-signed) certifikát vytvoří `python -m hlidac_reels.provenance
   --make-cert SLOŽKA`; certifikát a klíč patří mimo repozitář.

Sítě (Meta, Threads, X) metadata při převodu videa obvykle zahodí; platí pro soubor, který vydáváme (Pro X, stažení).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import struct
import tempfile
from pathlib import Path

log = logging.getLogger(__name__)

DIGITAL_SOURCE_TYPE = "http://cv.iptc.org/newscodes/digitalsourcetype/compositeWithTrainedAlgorithmicMedia"
DESCRIPTION = ("Video cosepece.cz: texty připravila umělá inteligence (AI) z otevřených dat Poslanecké sněmovny, "
               "může se mýlit. Ověřte na cosepece.cz.")
CREATOR_TOOL = "cosepece.cz Reels"
# box uuid s XMP v souborech ISO BMFF (MP4), Adobe XMP Specification Part 3
XMP_UUID = bytes.fromhex("BE7ACFCB97A942E89C71999491E3AFAC")
ENV_CERT = "REELS_C2PA_CERT"
ENV_KEY = "REELS_C2PA_KEY"


def xmp_packet() -> bytes:
    """XMP s IPTC DigitalSourceType a popisem (UTF-8)."""
    xml = f"""<?xpacket begin="﻿" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about=""
    xmlns:Iptc4xmpExt="http://iptc.org/std/Iptc4xmpExt/2008-02-29/"
    xmlns:dc="http://purl.org/dc/elements/1.1/"
    xmlns:xmp="http://ns.adobe.com/xap/1.0/">
   <Iptc4xmpExt:DigitalSourceType>{DIGITAL_SOURCE_TYPE}</Iptc4xmpExt:DigitalSourceType>
   <xmp:CreatorTool>{CREATOR_TOOL}</xmp:CreatorTool>
   <dc:description><rdf:Alt><rdf:li xml:lang="x-default">{DESCRIPTION}</rdf:li></rdf:Alt></dc:description>
  </rdf:Description>
 </rdf:RDF>
</x:xmpmeta>
<?xpacket end="w"?>"""
    return xml.encode("utf-8")


def _top_boxes(path: Path) -> list[tuple[bytes, int, int, bytes]]:
    """Boxy nejvyšší úrovně MP4: (typ, začátek, délka, prvních 16 bajtů obsahu)."""
    out = []
    size_total = path.stat().st_size
    with path.open("rb") as f:
        pos = 0
        while pos + 8 <= size_total:
            f.seek(pos)
            size, kind = struct.unpack(">I4s", f.read(8))
            header = 8
            if size == 1:
                size = struct.unpack(">Q", f.read(8))[0]
                header = 16
            elif size == 0:
                size = size_total - pos
            if size < header:
                raise ValueError(f"poškozený box MP4 na pozici {pos}")
            out.append((kind, pos, size, f.read(16)))
            pos += size
    return out


def has_xmp(path: str | Path) -> bool:
    return any(k == b"uuid" and head == XMP_UUID for k, _, _, head in _top_boxes(Path(path)))


def add_xmp(path: str | Path) -> bool:
    """Připojí box uuid s XMP na konec MP4; False = soubor ho už má (nic se nemění)."""
    path = Path(path)
    if has_xmp(path):
        return False
    payload = XMP_UUID + xmp_packet()
    with path.open("ab") as f:
        f.write(struct.pack(">I4s", 8 + len(payload), b"uuid") + payload)
    return True


def manifest_json() -> str:
    return json.dumps({
        "claim_generator_info": [{"name": CREATOR_TOOL, "version": "1"}],
        "title": "Reel cosepece.cz",
        "format": "video/mp4",
        "assertions": [
            {"label": "c2pa.actions.v2", "data": {"actions": [
                {"action": "c2pa.created", "digitalSourceType": DIGITAL_SOURCE_TYPE,
                 "description": DESCRIPTION, "softwareAgent": {"name": CREATOR_TOOL}},
            ]}},
        ],
    }, ensure_ascii=False)


def sign_c2pa(path: str | Path, cert_pem: bytes, key_pem: bytes) -> None:
    """Podepíše MP4 manifestem C2PA (na místě, přes dočasný soubor vedle)."""
    import c2pa  # volitelná závislost (pyproject: extra c2pa)

    path = Path(path)
    info = c2pa.C2paSignerInfo(c2pa.C2paSigningAlg.ES256, cert_pem, key_pem, None)
    fd, tmp = tempfile.mkstemp(suffix=".mp4", dir=path.parent)
    os.close(fd)
    tmp_path = Path(tmp)
    try:
        tmp_path.unlink()
        with c2pa.Signer.from_info(info) as signer, c2pa.Builder.from_json(manifest_json()) as builder:
            builder.sign_file(str(path), str(tmp_path), signer)
        tmp_path.replace(path)
    finally:
        tmp_path.unlink(missing_ok=True)


def label_video(path: str | Path) -> dict:
    """XMP vždy, C2PA když jsou nastavené REELS_C2PA_CERT a REELS_C2PA_KEY. Vrací, co se udělalo.
    Chyba C2PA video nezastaví (zůstane s XMP), jen se zaloguje bez obsahu klíče."""
    done = {"xmp": add_xmp(path) or has_xmp(path), "c2pa": False}
    cert, key = os.environ.get(ENV_CERT), os.environ.get(ENV_KEY)
    if not (cert and key):
        return done
    try:
        sign_c2pa(path, Path(cert).read_bytes(), Path(key).read_bytes())
        done["c2pa"] = True
    except Exception as e:  # noqa: BLE001 – podpis je pojistka navíc, render kvůli němu nepadá
        log.warning("C2PA podpis selhal (%s), video má jen XMP", type(e).__name__)
    return done


def make_cert(folder: str | Path, name: str = "cosepece.cz Reels") -> tuple[Path, Path]:
    """Vlastní certifikační autorita a podpisový certifikát ES256 pro C2PA (self-signed, platnost 5 let).
    Vrací (řetěz PEM, klíč PEM). Soubory nepatří do gitu."""
    from datetime import datetime, timedelta, timezone

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"{name} CA"),
                         x509.NameAttribute(NameOID.ORGANIZATION_NAME, "cosepece.cz")])
    ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name).public_key(ca_key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=1))
          .not_valid_after(now + timedelta(days=3650))
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                                       data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                       crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
          .sign(ca_key, hashes.SHA256()))
    key = ec.generate_private_key(ec.SECP256R1())
    leaf = (x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name),
                                     x509.NameAttribute(NameOID.ORGANIZATION_NAME, "cosepece.cz")]))
            .issuer_name(ca_name).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=1825))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False,
                                         data_encipherment=False, key_agreement=False, key_cert_sign=False,
                                         crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.EMAIL_PROTECTION]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    chain = folder / "c2pa-chain.pem"
    key_file = folder / "c2pa-key.pem"
    chain.write_bytes(leaf.public_bytes(serialization.Encoding.PEM) + ca.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    return chain, key_file


def main() -> None:
    ap = argparse.ArgumentParser(description="Označení AI v MP4 (XMP + volitelně C2PA).")
    ap.add_argument("videos", nargs="*", type=Path, help="MP4 k označení (na místě)")
    ap.add_argument("--make-cert", type=Path, metavar="SLOŽKA",
                    help="vytvoří vlastní certifikát a klíč ES256 pro C2PA (mimo repozitář!)")
    args = ap.parse_args()
    if args.make_cert:
        chain, key = make_cert(args.make_cert)
        print(f"{ENV_CERT}={chain}\n{ENV_KEY}={key}")
    for v in args.videos:
        print(v, label_video(v))


if __name__ == "__main__":
    main()
