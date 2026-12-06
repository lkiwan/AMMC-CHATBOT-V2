"""Étape 58 — cache disque des PDF : clé stable et éviction par plafond.

Le relais sert les fichiers depuis un cache disque (FileResponse :
Content-Length + Range, ce qu'exige la visionneuse iOS). Ces tests
couvrent les deux aides pures d'api/pdf_resolver.py : l'empreinte qui
nomme le fichier cache, et la suppression des plus vieux fichiers
quand le plafond est dépassé.
"""

import os
import time

from api.pdf_resolver import cache_key_for, evict_cache_to_cap

U1 = "https://www.ammc.ma/fr/espace-emetteurs/etats-financiers/cosumar-rfa-2021"
U2 = "https://www.ammc.ma/fr/espace-emetteurs/etats-financiers/addoha-rfa-2025"


def test_cache_key_stable_and_distinct():
    assert cache_key_for(U1) == cache_key_for(U1)
    assert cache_key_for(U1) != cache_key_for(U2)
    assert len(cache_key_for(U1)) == 64  # sha256 hex


def _make(directory, name, size, age_seconds):
    path = directory / name
    path.write_bytes(b"x" * size)
    past = time.time() - age_seconds
    os.utime(path, (past, past))
    return path


def test_eviction_removes_oldest_first(tmp_path):
    old = _make(tmp_path, "a.pdf", 400, age_seconds=300)
    mid = _make(tmp_path, "b.pdf", 400, age_seconds=200)
    new = _make(tmp_path, "c.pdf", 400, age_seconds=100)
    evict_cache_to_cap(tmp_path, cap_bytes=900, keep=new)
    assert not old.exists()  # 1200 -> 800 : seul le plus vieux saute
    assert mid.exists()
    assert new.exists()


def test_eviction_never_deletes_keep(tmp_path):
    old = _make(tmp_path, "a.pdf", 400, age_seconds=300)
    mid = _make(tmp_path, "b.pdf", 400, age_seconds=200)
    evict_cache_to_cap(tmp_path, cap_bytes=100, keep=old)
    assert old.exists()  # protégé même s'il est le plus vieux
    assert not mid.exists()


def test_eviction_noop_under_cap(tmp_path):
    only = _make(tmp_path, "a.pdf", 100, age_seconds=10)
    evict_cache_to_cap(tmp_path, cap_bytes=1000, keep=only)
    assert only.exists()


def test_eviction_ignores_non_pdf_and_missing_dir(tmp_path):
    note = _make(tmp_path, "note.txt", 5000, age_seconds=10)
    evict_cache_to_cap(tmp_path, cap_bytes=10)
    assert note.exists()  # seuls les .pdf comptent
    evict_cache_to_cap(tmp_path / "absent", cap_bytes=10)  # ne lève pas
