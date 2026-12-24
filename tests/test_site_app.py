"""Tests Node du stockage de session et des interactions des photos."""

import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
APP_JS = Path(__file__).resolve().parents[1] / "site" / "app.js"
INDEX_HTML = Path(__file__).resolve().parents[1] / "site" / "index.html"

pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js requis pour ces tests")


def _run_node(script: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [NODE, "-e", script, str(APP_JS)],
        capture_output=True,
        text=True,
        timeout=15,
    )


def test_cle_stockee_30_jours_avec_expiration():
    proc = _run_node(
        r"""
const assert = require('node:assert/strict');
const app = require(process.argv[1]);
const maintenant = 1700000000000;
const ttl = 30 * 24 * 60 * 60 * 1000;
const persistant = app.encoderCleStockage('cle-secrete', true, maintenant);
const session = app.encoderCleStockage('cle-secrete', false, maintenant);

assert.equal(app.DUREE_CONNEXION_MS, ttl);
assert.equal(JSON.parse(persistant).expire, maintenant + ttl);
assert.equal(JSON.parse(session).expire, null);
assert.equal(app.decoderCleStockage(persistant, maintenant + ttl - 1), 'cle-secrete');
assert.equal(app.decoderCleStockage(persistant, maintenant + ttl), null);
assert.equal(app.decoderCleStockage(session, maintenant + ttl * 2), 'cle-secrete');
assert.equal(app.decoderCleStockage('ancienne-cle-sans-expiration', maintenant), null);
assert.equal(app.decoderCleStockage('{json-invalide', maintenant), null);
"""
    )
    assert proc.returncode == 0, proc.stderr


def test_actions_photo_telechargement_et_appui_long():
    proc = _run_node(
        r"""
const assert = require('node:assert/strict');
const app = require(process.argv[1]);

class FakeElement {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.listeners = {};
    this.attributes = {};
  }
  appendChild(enfant) {
    this.children.push(enfant);
    return enfant;
  }
  addEventListener(type, fn) {
    (this.listeners[type] ||= []).push(fn);
  }
  setAttribute(nom, valeur) {
    this.attributes[nom] = valeur;
  }
  dispatch(type, props = {}) {
    const ev = Object.assign(
      {button: 0, clientX: 0, clientY: 0, preventDefault() {}},
      props
    );
    for (const fn of this.listeners[type] || []) fn.call(this, ev);
  }
}

global.document = {createElement: (tag) => new FakeElement(tag)};
let minuteur = null;
global.setTimeout = (fn, ms) => {
  minuteur = {fn, ms};
  return 1;
};
global.clearTimeout = () => { minuteur = null; };

const wrap = new FakeElement('div');
const img = new FakeElement('img');
const photo = {
  src: 'https://photos.example/p/1.webp',
  name: 'IMG_1.jpg',
  path: 'Photos/2024/07/IMG_1.jpg'
};
let ouverte = null;
app.ajouterActionsPhoto(wrap, img, photo, (p) => { ouverte = p; });

const actions = wrap.children[0];
const info = actions.children[0];
const telecharger = actions.children[1];
assert.equal(actions.className, 'photo-actions');
assert.equal(info.className, 'photo-action photo-nextcloud');
assert.equal(info.textContent, 'N');
assert.equal(telecharger.className, 'photo-action photo-download');
assert.equal(telecharger.textContent, '↓');
assert.equal(telecharger.href, photo.src);
assert.equal(telecharger.download, 'IMG_1.webp');
assert.equal(app.nomFichierTelechargement({
  src: 'https://cloud.example/s/token/download?path=/Photos/IMG_2.JPG',
  name: 'IMG_2.JPG'
}), 'IMG_2.JPG');
assert.equal(telecharger.target, '_blank');
assert.equal(telecharger.rel, 'noopener');

info.dispatch('click');
assert.equal(ouverte, photo);

ouverte = null;
img.dispatch('pointerdown', {clientX: 10, clientY: 10});
assert.equal(minuteur.ms, app.APPUI_LONG_MS);
const declencherAppui = minuteur.fn;
minuteur = null;
declencherAppui();
assert.equal(ouverte, photo);

ouverte = null;
img.dispatch('pointerdown', {clientX: 10, clientY: 10});
img.dispatch('pointermove', {clientX: 31, clientY: 10});
assert.equal(minuteur, null);
assert.equal(ouverte, null);

img.dispatch('pointerdown', {clientX: 10, clientY: 10});
img.dispatch('pointerup');
assert.equal(minuteur, null);

ouverte = null;
let menuIntercept = false;
img.dispatch('contextmenu', {button: 2, preventDefault() { menuIntercept = true; }});
assert.equal(menuIntercept, true);
assert.equal(ouverte, photo);
"""
    )
    assert proc.returncode == 0, proc.stderr


def test_html_contient_session_et_details_photo():
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert 'id="rester" type="checkbox" checked' in html
    assert "Rester connecté 30 jours" in html
    for element_id in (
        "details-photo",
        "details-nom",
        "details-chemin",
        "copier-chemin",
        "telecharger-details",
        "fermer-details",
    ):
        assert f'id="{element_id}"' in html
